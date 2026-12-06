package com.kafianet.reddead.bootstrap;

import android.app.Activity;
import android.app.AppComponentFactory;
import android.app.Application;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.ContentProvider;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

import org.json.JSONObject;

/**
 * Red Dead only: initializes the private Turnip Vulkan driver before the game's
 * component class loader is created, while preserving the game's original factory.
 */
public final class RedDeadTurnipAppComponentFactory extends AppComponentFactory {
    private static final String TAG = "KafiaNet-RedDead-Turnip";
    private static final String TARGET_PACKAGE = "com.netflix.NGP.Kamo";
    private static final String ORIGINAL_FACTORY_META =
            "com.kafianet.reddead.ORIGINAL_APP_COMPONENT_FACTORY";
    private static final String DRIVER_ASSET =
            "assets/kafianet_red_dead/Turnip-v27.0.0-20261205-r4-Banners-AIO.zip";
    private static final String DRIVER_NAME = "libvulkan_freedreno.so";
    private static final long MAX_DRIVER_BYTES = 128L * 1024L * 1024L;

    private static volatile boolean initialized;
    private static AppComponentFactory originalFactory;

    private static native boolean nativeInitialize(
            String nativeLibraryDir,
            String appDataDir,
            String driverDirectory,
            String driverLibraryName);

    private static native String nativeBridgeVersion();

    @Override
    public ClassLoader instantiateClassLoader(ClassLoader cl, ApplicationInfo aInfo) {
        initializeTurnip(aInfo);
        AppComponentFactory original = resolveOriginalFactory(aInfo);
        try {
            if (original != null) {
                return original.instantiateClassLoader(cl, aInfo);
            }
        } catch (Throwable failure) {
            Log.e(TAG, "Original app class-loader factory failed; using framework fallback", failure);
        }
        return super.instantiateClassLoader(cl, aInfo);
    }

    @Override
    public Application instantiateApplication(ClassLoader cl, String className)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        AppComponentFactory original = originalFactory;
        return original != null
                ? original.instantiateApplication(cl, className)
                : super.instantiateApplication(cl, className);
    }

    @Override
    public Activity instantiateActivity(ClassLoader cl, String className, Intent intent)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        AppComponentFactory original = originalFactory;
        return original != null
                ? original.instantiateActivity(cl, className, intent)
                : super.instantiateActivity(cl, className, intent);
    }

    @Override
    public BroadcastReceiver instantiateReceiver(
            ClassLoader cl, String className, Intent intent)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        AppComponentFactory original = originalFactory;
        return original != null
                ? original.instantiateReceiver(cl, className, intent)
                : super.instantiateReceiver(cl, className, intent);
    }

    @Override
    public ContentProvider instantiateProvider(ClassLoader cl, String className)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        AppComponentFactory original = originalFactory;
        return original != null
                ? original.instantiateProvider(cl, className)
                : super.instantiateProvider(cl, className);
    }

    @Override
    public Service instantiateService(ClassLoader cl, String className, Intent intent)
            throws InstantiationException, IllegalAccessException, ClassNotFoundException {
        AppComponentFactory original = originalFactory;
        return original != null
                ? original.instantiateService(cl, className, intent)
                : super.instantiateService(cl, className, intent);
    }

    private static synchronized AppComponentFactory resolveOriginalFactory(ApplicationInfo info) {
        if (originalFactory != null || info == null || info.metaData == null) {
            return originalFactory;
        }
        String className = info.metaData.getString(ORIGINAL_FACTORY_META, "");
        if (className == null || className.trim().isEmpty()
                || className.equals(RedDeadTurnipAppComponentFactory.class.getName())) {
            return null;
        }
        className = className.trim();
        if (className.startsWith(".")) {
            className = info.packageName + className;
        } else if (!className.contains(".")) {
            className = info.packageName + "." + className;
        }
        try {
            ClassLoader loader = RedDeadTurnipAppComponentFactory.class.getClassLoader();
            Class<?> type = Class.forName(className, true, loader);
            Object instance = type.getDeclaredConstructor().newInstance();
            if (instance instanceof AppComponentFactory) {
                originalFactory = (AppComponentFactory) instance;
                Log.i(TAG, "Chained original AppComponentFactory: " + className);
            } else {
                Log.e(TAG, "Original factory is not an AppComponentFactory: " + className);
            }
        } catch (Throwable failure) {
            Log.e(TAG, "Unable to instantiate original app factory: " + className, failure);
        }
        return originalFactory;
    }

    private static synchronized void initializeTurnip(ApplicationInfo info) {
        if (initialized) return;
        initialized = true;

        if (info == null || !TARGET_PACKAGE.equals(info.packageName)) {
            Log.w(TAG, "Wrong package; Red Dead bootstrap is disabled.");
            return;
        }
        if (Build.VERSION.SDK_INT < 29) {
            Log.w(TAG, "Android 10/API 29 is required for early class-loader initialization.");
            return;
        }
        if (!Arrays.asList(Build.SUPPORTED_ABIS).contains("arm64-v8a")) {
            Log.w(TAG, "The Red Dead Turnip bridge is arm64-v8a only.");
            return;
        }

        File appData = new File(info.dataDir);
        File filesDir = new File(appData, "files");
        File crashMarker = new File(filesDir, "kafianet_red_dead_turnip.pending");
        if (crashMarker.exists()) {
            // A previous launch did not clear the marker: skip custom code once to avoid a boot loop.
            if (!crashMarker.delete()) {
                Log.w(TAG, "Could not clear previous crash marker; continuing with stock Vulkan.");
            }
            Log.e(TAG, "Previous custom-driver startup did not reach its health checkpoint; skipping Turnip.");
            return;
        }

        File driverDir = extractPrivateDriver(info, filesDir);
        if (driverDir == null) {
            Log.w(TAG, "Verified private Turnip driver is unavailable; leaving stock Vulkan active.");
            return;
        }

        if (info.nativeLibraryDir == null || info.nativeLibraryDir.isEmpty()) {
            Log.e(TAG, "ApplicationInfo.nativeLibraryDir is missing; cannot install native hooks.");
            return;
        }

        try {
            // The .so files are extracted to nativeLibraryDir by useLegacyPackaging=true.
            System.loadLibrary("shadowhook");
            System.loadLibrary("bytehook");
            System.loadLibrary("kafianet_red_dead_bridge");
        } catch (Throwable loadFailure) {
            Log.e(TAG, "Could not load the native hook dependencies; stock driver remains available.", loadFailure);
            return;
        }

        if (!filesDir.exists() && !filesDir.mkdirs()) {
            Log.e(TAG, "Could not create private app files directory.");
            return;
        }
        try (FileOutputStream marker = new FileOutputStream(crashMarker)) {
            marker.write("native-init-pending".getBytes(StandardCharsets.UTF_8));
            marker.getFD().sync();
        } catch (Throwable markerFailure) {
            Log.e(TAG, "Could not create native-driver crash guard; refusing to activate Turnip.", markerFailure);
            return;
        }

        boolean activated = false;
        try {
            activated = nativeInitialize(
                    info.nativeLibraryDir,
                    info.dataDir,
                    driverDir.getAbsolutePath(),
                    DRIVER_NAME);
            Log.i(TAG, "Native Turnip bridge activation=" + activated
                    + ", bridge=" + nativeBridgeVersion());
        } catch (Throwable failure) {
            Log.e(TAG, "Native Turnip initialization failed; stock driver remains available.", failure);
        }

        if (!activated) {
            if (crashMarker.exists()) crashMarker.delete();
            return;
        }

        // Keep the crash marker until the process survives the initial native startup window.
        Thread healthCheckpoint = new Thread(() -> {
            try {
                Thread.sleep(12000L);
                if (crashMarker.exists() && !crashMarker.delete()) {
                    Log.w(TAG, "Could not clear healthy-start marker: " + crashMarker);
                } else {
                    Log.i(TAG, "Turnip startup health checkpoint passed.");
                }
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }
        }, "KafiaNet-RedDead-Turnip-Health");
        healthCheckpoint.setDaemon(true);
        healthCheckpoint.start();
    }

    private static File extractPrivateDriver(ApplicationInfo info, File filesDir) {
        File driverDir = new File(filesDir, "kafianet_red_dead_turnip");
        File library = new File(driverDir, DRIVER_NAME);
        File metadata = new File(driverDir, "meta.json");

        if (library.isFile() && library.length() > 0 && metadata.isFile()) {
            return driverDir;
        }

        File temporaryDir = new File(filesDir, "kafianet_red_dead_turnip.tmp");
        deleteTree(temporaryDir);
        if (!temporaryDir.mkdirs()) {
            Log.e(TAG, "Could not create private Turnip extraction directory.");
            return null;
        }

        File temporaryLibrary = new File(temporaryDir, DRIVER_NAME);
        File temporaryMetadata = new File(temporaryDir, "meta.json");
        try (ZipFile apk = new ZipFile(info.sourceDir)) {
            ZipEntry driverAsset = apk.getEntry(DRIVER_ASSET);
            if (driverAsset == null || driverAsset.getSize() <= 0) {
                throw new IllegalStateException("Turnip driver asset is missing from the patched base APK.");
            }
            try (InputStream in = apk.getInputStream(driverAsset);
                 java.util.zip.ZipInputStream zip = new java.util.zip.ZipInputStream(in)) {
                boolean foundLibrary = false;
                boolean foundMetadata = false;
                java.util.zip.ZipEntry entry;
                byte[] buffer = new byte[64 * 1024];
                long totalLibraryBytes = 0L;
                while ((entry = zip.getNextEntry()) != null) {
                    String name = entry.getName();
                    if (entry.isDirectory()) continue;
                    if (!"meta.json".equals(name) && !DRIVER_NAME.equals(name)) {
                        throw new SecurityException("Unexpected entry in pinned Turnip ZIP: " + name);
                    }
                    File output = "meta.json".equals(name) ? temporaryMetadata : temporaryLibrary;
                    try (FileOutputStream out = new FileOutputStream(output)) {
                        int count;
                        while ((count = zip.read(buffer)) != -1) {
                            totalLibraryBytes += count;
                            if (totalLibraryBytes > MAX_DRIVER_BYTES) {
                                throw new SecurityException("Turnip driver exceeds the extraction size limit.");
                            }
                            out.write(buffer, 0, count);
                        }
                        out.getFD().sync();
                    }
                    if ("meta.json".equals(name)) foundMetadata = true;
                    if (DRIVER_NAME.equals(name)) foundLibrary = true;
                }
                if (!foundLibrary || !foundMetadata) {
                    throw new IllegalStateException("Turnip archive is incomplete.");
                }
            }

            String metaText = readText(temporaryMetadata);
            JSONObject meta = new JSONObject(metaText);
            if (meta.optInt("schemaVersion", 0) != 1
                    || !"Mesa".equalsIgnoreCase(meta.optString("vendor", ""))
                    || !DRIVER_NAME.equals(meta.optString("libraryName", ""))
                    || meta.optInt("minApi", 1000) > Build.VERSION.SDK_INT
                    || meta.optString("driverVersion", "").trim().isEmpty()) {
                throw new SecurityException("Turnip metadata is invalid or incompatible with this Android version.");
            }

            temporaryLibrary.setReadable(true, true);
            temporaryLibrary.setExecutable(true, true);
            temporaryMetadata.setReadable(true, true);
            deleteTree(driverDir);
            if (!temporaryDir.renameTo(driverDir)) {
                throw new IllegalStateException("Could not atomically publish the private Turnip driver.");
            }
            Log.i(TAG, "Verified Turnip driver extracted into private app storage: " + library);
            return driverDir;
        } catch (Throwable failure) {
            Log.e(TAG, "Turnip asset extraction/validation failed.", failure);
            deleteTree(temporaryDir);
            return null;
        }
    }

    private static String readText(File file) throws Exception {
        try (FileInputStream in = new FileInputStream(file);
             ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int count;
            while ((count = in.read(buffer)) != -1) {
                if (out.size() + count > 64 * 1024) {
                    throw new SecurityException("Turnip metadata is unexpectedly large.");
                }
                out.write(buffer, 0, count);
            }
            return out.toString("UTF-8");
        }
    }

    private static void deleteTree(File file) {
        if (file == null || !file.exists()) return;
        File[] children = file.listFiles();
        if (children != null) {
            for (File child : children) deleteTree(child);
        }
        if (!file.delete()) Log.w(TAG, "Could not delete temporary file: " + file);
    }
}
