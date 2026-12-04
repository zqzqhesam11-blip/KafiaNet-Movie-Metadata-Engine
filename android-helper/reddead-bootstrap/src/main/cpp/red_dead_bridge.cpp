#include <jni.h>
#include <android/log.h>
#include <android/dlext.h>
#include <dlfcn.h>
#include <vulkan/vulkan.h>

#include <bytehook.h>
#include <shadowhook.h>
#include <adrenotools/driver.h>

#include <atomic>
#include <cstring>
#include <string>

#define TAG "KafiaNet-RedDead-Turnip"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, TAG, __VA_ARGS__)

namespace {
void* g_vulkan_handle = nullptr;
PFN_vkGetInstanceProcAddr g_get_instance_proc_addr = nullptr;
PFN_vkCreateInstance g_create_instance = nullptr;
std::atomic<bool> g_ready{false};
std::string g_app_data_dir;
std::string g_native_library_dir;

bool contains_vulkan_name(const char* name) {
    return name != nullptr && std::strstr(name, "libvulkan.so") != nullptr;
}

bool begins_with_app_path(const char* value, const std::string& prefix) {
    if (value == nullptr || prefix.empty()
            || std::strncmp(value, prefix.c_str(), prefix.size()) != 0) {
        return false;
    }
    return value[prefix.size()] == '\\0' || value[prefix.size()] == '/';
}

bool allow_game_caller(const char* caller_path, void*) {
    if (caller_path == nullptr) return false;
    if (std::strstr(caller_path, "libkafianet_red_dead_bridge.so") != nullptr
            || std::strstr(caller_path, "libbytehook.so") != nullptr
            || std::strstr(caller_path, "libshadowhook.so") != nullptr
            || std::strstr(caller_path, "libhook_impl.so") != nullptr
            || std::strstr(caller_path, "libmain_hook.so") != nullptr
            || std::strstr(caller_path, "libvulkan_freedreno.so") != nullptr) {
        return false;
    }
    if (begins_with_app_path(caller_path, g_app_data_dir)
            || begins_with_app_path(caller_path, g_native_library_dir)) {
        return true;
    }
    return std::strncmp(caller_path, "/data/app/", 10) == 0
            && std::strstr(caller_path, ".apk!/lib/arm64-v8a/") != nullptr;
}


void hook_status(
        bytehook_stub_t,
        int status,
        const char* caller_path,
        const char* symbol,
        void*,
        void*,
        void*) {
    if (status == BYTEHOOK_STATUS_CODE_OK) {
        LOGI("Hook attached: %s from %s",
             symbol != nullptr ? symbol : "?",
             caller_path != nullptr ? caller_path : "?");
    } else {
        LOGW("Hook not attached (status=%d): %s from %s",
             status,
             symbol != nullptr ? symbol : "?",
             caller_path != nullptr ? caller_path : "?");
    }
}

void* hook_dlopen(const char* filename, int flags) {
    BYTEHOOK_STACK_SCOPE();
    if (g_ready.load() && contains_vulkan_name(filename)) {
        LOGI("Redirecting dlopen(%s) to private Turnip handle", filename);
        return g_vulkan_handle;
    }
    return BYTEHOOK_CALL_PREV(hook_dlopen, filename, flags);
}

void* hook_android_dlopen_ext(
        const char* filename,
        int flags,
        const android_dlextinfo* extinfo) {
    BYTEHOOK_STACK_SCOPE();
    if (g_ready.load() && contains_vulkan_name(filename)) {
        LOGI("Redirecting android_dlopen_ext(%s) to private Turnip handle", filename);
        return g_vulkan_handle;
    }
    return BYTEHOOK_CALL_PREV(hook_android_dlopen_ext, filename, flags, extinfo);
}

void* hook_dlsym(void* handle, const char* symbol) {
    BYTEHOOK_STACK_SCOPE();
    if (g_ready.load() && symbol != nullptr && std::strncmp(symbol, "vk", 2) == 0
            && (handle == g_vulkan_handle || handle == RTLD_DEFAULT)
            && g_get_instance_proc_addr != nullptr) {
        PFN_vkVoidFunction function = g_get_instance_proc_addr(VK_NULL_HANDLE, symbol);
        if (function != nullptr) return reinterpret_cast<void*>(function);
    }
    return BYTEHOOK_CALL_PREV(hook_dlsym, handle, symbol);
}

int hook_dlclose(void* handle) {
    BYTEHOOK_STACK_SCOPE();
    if (g_ready.load() && handle == g_vulkan_handle) {
        LOGI("Keeping the private Turnip handle alive for the app process.");
        return 0;
    }
    return BYTEHOOK_CALL_PREV(hook_dlclose, handle);
}

VKAPI_ATTR VkResult VKAPI_CALL hook_vkCreateInstance(
        const VkInstanceCreateInfo* create_info,
        const VkAllocationCallbacks* allocator,
        VkInstance* instance);

VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL hook_vkGetInstanceProcAddr(
        VkInstance instance,
        const char* name) {
    BYTEHOOK_STACK_SCOPE();
    if (name == nullptr || g_get_instance_proc_addr == nullptr) return nullptr;
    if (std::strcmp(name, "vkGetInstanceProcAddr") == 0) {
        return reinterpret_cast<PFN_vkVoidFunction>(hook_vkGetInstanceProcAddr);
    }
    if (std::strcmp(name, "vkCreateInstance") == 0) {
        return reinterpret_cast<PFN_vkVoidFunction>(hook_vkCreateInstance);
    }
    return g_get_instance_proc_addr(instance, name);
}

VKAPI_ATTR VkResult VKAPI_CALL hook_vkCreateInstance(
        const VkInstanceCreateInfo* create_info,
        const VkAllocationCallbacks* allocator,
        VkInstance* instance) {
    BYTEHOOK_STACK_SCOPE();
    if (g_create_instance == nullptr) return VK_ERROR_INITIALIZATION_FAILED;
    VkResult result = g_create_instance(create_info, allocator, instance);
    if (result == VK_SUCCESS && instance != nullptr && *instance != VK_NULL_HANDLE) {
        LOGI("Turnip vkCreateInstance succeeded.");
    } else {
        LOGW("Turnip vkCreateInstance returned VkResult=%d", static_cast<int>(result));
    }
    return result;
}

bool install_bytehook(const char* symbol, void* replacement) {
    // Restrict the PLT/GOT interception to Red Dead's own extracted native
    // libraries and its APK-mapped arm64 native objects. Do not hook Android
    // framework/HWUI callers merely because they share the process.
    bytehook_stub_t stub = bytehook_hook_partial(
            allow_game_caller,
            nullptr,
            nullptr,
            symbol,
            replacement,
            hook_status,
            nullptr);
    if (stub == nullptr) {
        LOGW("ByteHook did not create a process-local hook for %s", symbol);
        return false;
    }
    return true;
}
} // namespace

extern "C" JNIEXPORT jboolean JNICALL
Java_com_kafianet_reddead_bootstrap_RedDeadTurnipAppComponentFactory_nativeInitialize(
        JNIEnv* env,
        jclass,
        jstring native_library_dir,
        jstring app_data_dir,
        jstring driver_directory,
        jstring driver_library_name) {
    const char* native_dir = env->GetStringUTFChars(native_library_dir, nullptr);
    const char* data_dir = env->GetStringUTFChars(app_data_dir, nullptr);
    const char* driver_dir = env->GetStringUTFChars(driver_directory, nullptr);
    const char* driver_name = env->GetStringUTFChars(driver_library_name, nullptr);

    g_native_library_dir = native_dir != nullptr ? native_dir : "";
    g_app_data_dir = data_dir != nullptr ? data_dir : "";
    const std::string custom_driver_dir = driver_dir != nullptr ? driver_dir : "";
    const std::string custom_driver_name = driver_name != nullptr ? driver_name : "";

    if (native_dir) env->ReleaseStringUTFChars(native_library_dir, native_dir);
    if (data_dir) env->ReleaseStringUTFChars(app_data_dir, data_dir);
    if (driver_dir) env->ReleaseStringUTFChars(driver_directory, driver_dir);
    if (driver_name) env->ReleaseStringUTFChars(driver_library_name, driver_name);

    const std::string private_driver_prefix =
            g_app_data_dir + "/files/kafianet_red_dead_turnip";
    if (g_native_library_dir.empty() || g_app_data_dir.empty()
            || custom_driver_dir.empty()
            || custom_driver_name != "libvulkan_freedreno.so"
            || custom_driver_dir.rfind(private_driver_prefix, 0) != 0) {
        LOGE("Invalid Red Dead Turnip paths or non-private driver directory.");
        return JNI_FALSE;
    }

    std::string driver_dir_with_slash = custom_driver_dir;
    if (driver_dir_with_slash.back() != '/') driver_dir_with_slash.push_back('/');

    void* handle = adrenotools_open_libvulkan(
            RTLD_NOW | RTLD_LOCAL,
            ADRENOTOOLS_DRIVER_CUSTOM,
            nullptr,
            g_native_library_dir.c_str(),
            driver_dir_with_slash.c_str(),
            custom_driver_name.c_str(),
            nullptr,
            nullptr);
    if (handle == nullptr) {
        const char* error = dlerror();
        LOGE("adrenotools_open_libvulkan failed: %s", error != nullptr ? error : "unknown error");
        return JNI_FALSE;
    }

    auto get_proc = reinterpret_cast<PFN_vkGetInstanceProcAddr>(
            dlsym(handle, "vkGetInstanceProcAddr"));
    if (get_proc == nullptr) {
        LOGE("Custom Turnip library has no vkGetInstanceProcAddr.");
        return JNI_FALSE;
    }

    auto create_instance = reinterpret_cast<PFN_vkCreateInstance>(
            get_proc(VK_NULL_HANDLE, "vkCreateInstance"));
    if (create_instance == nullptr) {
        LOGE("Custom Turnip library has no vkCreateInstance.");
        return JNI_FALSE;
    }

    // Warm the driver before application native libraries begin loading.
    auto enumerate_extensions =
            reinterpret_cast<PFN_vkEnumerateInstanceExtensionProperties>(
                    get_proc(VK_NULL_HANDLE, "vkEnumerateInstanceExtensionProperties"));
    if (enumerate_extensions == nullptr) {
        LOGE("Turnip does not export vkEnumerateInstanceExtensionProperties.");
        return JNI_FALSE;
    }
    uint32_t extension_count = 0;
    VkResult extension_result = enumerate_extensions(nullptr, &extension_count, nullptr);
    if (extension_result != VK_SUCCESS) {
        LOGE("Turnip extension preflight failed: VkResult=%d",
             static_cast<int>(extension_result));
        return JNI_FALSE;
    }

    const int shadow_status = shadowhook_init(SHADOWHOOK_MODE_SHARED, false);
    if (shadow_status != SHADOWHOOK_ERRNO_OK) {
        LOGE("ShadowHook initialization failed: %d", shadow_status);
        return JNI_FALSE;
    }
    const int byte_status = bytehook_init(BYTEHOOK_MODE_AUTOMATIC, false);
    if (byte_status != BYTEHOOK_STATUS_CODE_OK) {
        LOGE("ByteHook initialization failed: %d", byte_status);
        return JNI_FALSE;
    }

    // ByteHook 1.0.10 creates its ELF manager during bytehook_init().
    // Therefore the ignore rules must be registered after successful init,
    // and before any Red Dead-specific interception hooks are installed.
    const char* ignored_libraries[] = {
        "libkafianet_red_dead_bridge.so",
        "libbytehook.so",
        "libshadowhook.so",
        "libhook_impl.so",
        "libmain_hook.so",
        "libvulkan_freedreno.so"
    };
    for (const char* library : ignored_libraries) {
        const int ignored = bytehook_add_ignore(library);
        if (ignored != BYTEHOOK_STATUS_CODE_OK) {
            LOGE("ByteHook could not ignore %s (status=%d)", library, ignored);
            return JNI_FALSE;
        }
    }

    g_vulkan_handle = handle;
    g_get_instance_proc_addr = get_proc;
    g_create_instance = create_instance;

    bool hooks_ok = true;
    hooks_ok = install_bytehook("dlopen", reinterpret_cast<void*>(hook_dlopen)) && hooks_ok;
    hooks_ok = install_bytehook("android_dlopen_ext",
                                reinterpret_cast<void*>(hook_android_dlopen_ext)) && hooks_ok;
    hooks_ok = install_bytehook("dlsym", reinterpret_cast<void*>(hook_dlsym)) && hooks_ok;
    hooks_ok = install_bytehook("dlclose", reinterpret_cast<void*>(hook_dlclose)) && hooks_ok;
    hooks_ok = install_bytehook("vkGetInstanceProcAddr",
                                reinterpret_cast<void*>(hook_vkGetInstanceProcAddr)) && hooks_ok;
    hooks_ok = install_bytehook("vkCreateInstance",
                                reinterpret_cast<void*>(hook_vkCreateInstance)) && hooks_ok;

    if (!hooks_ok) {
        LOGE("One or more Red Dead-only ByteHook registrations failed; refusing to enable redirection.");
        g_vulkan_handle = nullptr;
        g_get_instance_proc_addr = nullptr;
        g_create_instance = nullptr;
        return JNI_FALSE;
    }

    g_ready.store(true);
    LOGI("Red Dead-only Turnip bridge is active; preflight extensions=%u",
         extension_count);
    return JNI_TRUE;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_kafianet_reddead_bootstrap_RedDeadTurnipAppComponentFactory_nativeBridgeVersion(
        JNIEnv* env,
        jclass) {
    const std::string version =
            std::string("ByteHook ") + bytehook_get_version()
            + ", ShadowHook " + shadowhook_get_version();
    return env->NewStringUTF(version.c_str());
}
