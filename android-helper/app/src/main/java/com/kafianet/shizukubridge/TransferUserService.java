package com.kafianet.shizukubridge;

import android.os.ParcelFileDescriptor;
import android.os.Process;
import android.system.Os;
import android.system.OsConstants;
import android.system.ErrnoException;
import android.system.StructStat;

import androidx.annotation.Keep;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.regex.Pattern;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

@Keep
public final class TransferUserService extends ITransferUserService.Stub {
    private final Map<String, CopyJob> jobs = new ConcurrentHashMap<>();
    private final Map<String, StreamFileJob> streamFiles = new ConcurrentHashMap<>();
    private volatile String lastStartError = "";

    private static final class CopyJob {
        final AtomicBoolean cancelled = new AtomicBoolean(false);
        volatile String state = "queued";
        volatile String error = "";
        volatile long totalBytes = 0;
        volatile long copiedBytes = 0;
        volatile int totalFiles = 0;
        volatile int copiedFiles = 0;
        volatile int skippedFiles = 0;
        volatile long skippedBytes = 0;
        final Set<String> completedPaths = ConcurrentHashMap.newKeySet();
        volatile long startedAt = System.currentTimeMillis();

        JSONObject toJson() {
            JSONObject json = new JSONObject();
            try {
                json.put("state", state);
                json.put("success", "complete".equals(state));
                json.put("error", error);
                json.put("totalBytes", totalBytes);
                json.put("copiedBytes", copiedBytes);
                json.put("totalFiles", totalFiles);
                json.put("copiedFiles", copiedFiles);
                json.put("skippedFiles", skippedFiles);
                json.put("skippedBytes", skippedBytes);
                json.put("percent", totalBytes > 0
                        ? Math.min(100, (int) (copiedBytes * 100L / totalBytes))
                        : ("complete".equals(state) ? 100 : 0));
                long elapsed = Math.max(1L, System.currentTimeMillis() - startedAt);
                json.put("bytesPerSecond", copiedBytes * 1000L / elapsed);
            } catch (Exception ignored) {
            }
            return json;
        }
    }

    private static final class StreamFileJob {
        volatile String state = "queued";
        volatile String error = "";
        final CountDownLatch completed = new CountDownLatch(1);

        JSONObject toJson() {
            JSONObject json = new JSONObject();
            try {
                json.put("state", state);
                json.put("error", error);
            } catch (Exception ignored) {
            }
            return json;
        }
    }

    public TransferUserService() {
    }

    @Override
    public String inspectDestination(String destination) {
        JSONObject result = new JSONObject();
        try {
            File root = checkedDestination(destination);
            StructStat stat = Os.stat(root.getAbsolutePath());
            boolean directory = OsConstants.S_ISDIR(stat.st_mode);
            result.put("path", root.getAbsolutePath());
            result.put("exists", true);
            result.put("missing", false);
            result.put("isDirectory", directory);
            result.put("canWrite", directory && root.canWrite());
        } catch (ErrnoException error) {
            boolean missing = error.errno == OsConstants.ENOENT
                    || error.errno == OsConstants.ENOTDIR;
            try {
                result.put("exists", false);
                result.put("missing", missing);
                result.put("isDirectory", false);
                result.put("error", error.toString());
            } catch (Exception ignored) {
            }
        } catch (Throwable error) {
            try {
                result.put("exists", false);
                result.put("missing", false);
                result.put("isDirectory", false);
                result.put("error", error.toString());
            } catch (Exception ignored) {
            }
        }
        return result.toString();
    }

    @Override
    public String clearSmallSavedDestination(String destination, long thresholdBytes) {
        JSONObject result = new JSONObject();
        try {
            final long maxAllowed = 100L * 1024L * 1024L;
            if (thresholdBytes <= 0L || thresholdBytes > maxAllowed) {
                throw new IllegalArgumentException("Invalid PUBG Saved cleanup threshold");
            }
            File root = checkedDestination(destination);
            String canonical = root.getCanonicalPath().replace(File.separatorChar, '/');
            String lower = canonical.toLowerCase();
            while (lower.endsWith("/")) lower = lower.substring(0, lower.length() - 1);
            boolean supported =
                    "/storage/emulated/0/android/data/com.tencent.ig/files/ue4game/"
                    .concat("shadowtrackerextra/shadowtrackerextra/saved").equals(lower)
                    || "/storage/emulated/0/android/data/com.tencent.igfit/files/ue4game/"
                    .concat("shadowtrackerextra/shadowtrackerextra/saved").equals(lower);
            if (!supported) throw new SecurityException("Cleanup is limited to PUBG Saved directories");
            if (!root.exists() || !root.isDirectory()) {
                throw new java.io.FileNotFoundException("PUBG Saved directory is missing");
            }
            java.util.ArrayList<File> entries = new java.util.ArrayList<>();
            long measuredBytes = measureSavedContents(root, thresholdBytes, entries);
            result.put("path", root.getAbsolutePath());
            result.put("sizeBytes", measuredBytes);
            if (measuredBytes >= thresholdBytes) {
                result.put("ok", true);
                result.put("cleaned", false);
                result.put("reason", "threshold_reached");
                return result.toString();
            }
            entries.sort((left, right) ->
                    Integer.compare(right.getAbsolutePath().length(), left.getAbsolutePath().length()));
            for (File entry : entries) {
                if (!entry.delete()) throw new java.io.IOException("Could not remove PUBG Saved child: " + entry);
            }
            result.put("ok", true);
            result.put("cleaned", true);
            result.put("reason", "below_100_mib");
        } catch (Throwable error) {
            try {
                result.put("ok", false);
                result.put("cleaned", false);
                result.put("error", error.toString());
            } catch (Exception ignored) {
            }
            android.util.Log.e("KafiaNetBridge", "PUBG Saved cleanup failed", error);
        }
        return result.toString();
    }

    private long measureSavedContents(File root, long thresholdBytes, java.util.List<File> entries)
            throws Exception {
        String rootPath = root.getCanonicalPath();
        java.util.ArrayDeque<File> pending = new java.util.ArrayDeque<>();
        File[] top = root.listFiles();
        if (top == null) throw new java.io.IOException("Could not enumerate PUBG Saved contents");
        for (File child : top) pending.addLast(child);
        java.util.HashSet<String> visited = new java.util.HashSet<>();
        long total = 0L;
        while (!pending.isEmpty()) {
            File current = pending.removeLast();
            String canonical = current.getCanonicalPath();
            if (!canonical.startsWith(rootPath + File.separator)) {
                throw new SecurityException("PUBG Saved child resolves outside Saved");
            }
            if (!visited.add(canonical)) throw new SecurityException("Repeated or cyclic Saved entry");
            StructStat stat = Os.lstat(current.getAbsolutePath());
            boolean symbolicLink = OsConstants.S_ISLNK(stat.st_mode);
            boolean directory = !symbolicLink && OsConstants.S_ISDIR(stat.st_mode);
            entries.add(current);
            if (directory) {
                File[] children = current.listFiles();
                if (children == null) throw new java.io.IOException("Could not enumerate Saved subdirectory");
                for (File child : children) pending.addLast(child);
            } else {
                total += Math.max(0L, stat.st_size);
                if (total >= thresholdBytes) return total;
            }
        }
        return total;
    }

    @Override
    public String ping() {
        return "uid=" + Process.myUid() + ";pid=" + Process.myPid();
    }

    private static final Pattern INSTALL_ID_PATTERN =
            Pattern.compile("[a-fA-F0-9]{24,64}");

    private static String readInstallOutput(File file, int maxBytes) {
        if (file == null || !file.isFile()) return "";
        try (FileInputStream input = new FileInputStream(file);
             ByteArrayOutputStream output = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int remaining = maxBytes;
            while (remaining > 0) {
                int count = input.read(buffer, 0, Math.min(buffer.length, remaining));
                if (count < 0) break;
                output.write(buffer, 0, count);
                remaining -= count;
            }
            return output.toString("UTF-8");
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static void deleteInstallTree(File file) {
        if (file == null || !file.exists()) return;
        if (file.isDirectory()) {
            File[] children = file.listFiles();
            if (children != null) {
                for (File child : children) deleteInstallTree(child);
            }
        }
        if (!file.delete()) {
            android.util.Log.w("KafiaNetBridge", "Could not remove staged install file: " + file);
        }
    }

    @Override
    public String installPackages(String installId, String[] apkPaths, boolean replace) {
        JSONObject result = new JSONObject();
        File stagingRoot = null;
        try {
            if (installId == null || !INSTALL_ID_PATTERN.matcher(installId).matches()) {
                throw new SecurityException("Invalid install session id");
            }
            File installBase = new File("/data/local/tmp/cnplayhub_install").getCanonicalFile();
            stagingRoot = new File(installBase, installId).getCanonicalFile();
            if (!installBase.equals(stagingRoot.getParentFile())
                    || !stagingRoot.isDirectory()) {
                throw new SecurityException("Install staging directory is invalid");
            }
            if (apkPaths == null || apkPaths.length < 1 || apkPaths.length > 32) {
                throw new IllegalArgumentException("Expected between 1 and 32 APK files");
            }

            List<String> command = new ArrayList<>();
            command.add("/system/bin/pm");
            command.add(apkPaths.length == 1 ? "install" : "install-multiple");
            if (replace) command.add("-r");

            for (String rawPath : apkPaths) {
                if (rawPath == null || rawPath.trim().isEmpty()) {
                    throw new IllegalArgumentException("An APK path is empty");
                }
                File apk = new File(rawPath).getCanonicalFile();
                if (!stagingRoot.equals(apk.getParentFile())
                        || !apk.isFile()
                        || apk.length() <= 0
                        || !apk.getName().toLowerCase(Locale.ROOT).endsWith(".apk")) {
                    throw new SecurityException("APK is outside the private install staging directory: " + rawPath);
                }
                command.add(apk.getAbsolutePath());
            }

            File outputFile = new File(stagingRoot, "pm_install.log");
            java.lang.Process installProcess = new ProcessBuilder(command)
                    .redirectErrorStream(true)
                    .redirectOutput(outputFile)
                    .start();
            int exitCode = installProcess.waitFor();
            String output = readInstallOutput(outputFile, 64 * 1024);
            String normalized = output.toLowerCase(Locale.ROOT);
            boolean success = exitCode == 0
                    && !normalized.contains("failure [")
                    && !normalized.contains("install_failed_");

            result.put("success", success);
            result.put("exitCode", exitCode);
            result.put("output", output);
            result.put("installId", installId);
            android.util.Log.i("KafiaNetBridge",
                    "Shizuku Package Manager install completed; success=" + success
                            + ", files=" + apkPaths.length + ", exitCode=" + exitCode);
        } catch (Throwable failure) {
            try {
                result.put("success", false);
                result.put("exitCode", -1);
                result.put("error", failure.toString());
            } catch (Exception ignored) {
            }
            android.util.Log.e("KafiaNetBridge", "Shizuku Package Manager install failed", failure);
        } finally {
            deleteInstallTree(stagingRoot);
        }
        return result.toString();
    }

    private static final String RED_DEAD_PACKAGE_NAME = "com.netflix.NGP.Kamo";

    private static final class PmCommandResult {
        final int exitCode;
        final String output;

        PmCommandResult(int exitCode, String output) {
            this.exitCode = exitCode;
            this.output = output == null ? "" : output;
        }
    }

    private static PmCommandResult runRedDeadPmCommand(
            List<String> command, File stagingRoot, String logName) throws Exception {
        File outputFile = new File(stagingRoot, logName);
        java.lang.Process process = new ProcessBuilder(command)
                .redirectErrorStream(true)
                .redirectOutput(outputFile)
                .start();
        int exitCode = process.waitFor();
        return new PmCommandResult(exitCode, readInstallOutput(outputFile, 64 * 1024));
    }

    private static boolean redDeadSignatureConflict(String output) {
        String normalized = output == null ? "" : output.toLowerCase(Locale.ROOT);
        return normalized.contains("install_failed_update_incompatible")
                || normalized.contains("signatures do not match")
                || normalized.contains("signature mismatch");
    }

    private static boolean isRedDeadPackageInstalled(File stagingRoot, String suffix)
            throws Exception {
        PmCommandResult query = runRedDeadPmCommand(
                java.util.Arrays.asList("/system/bin/pm", "path", RED_DEAD_PACKAGE_NAME),
                stagingRoot,
                "red_dead_package_path_" + suffix + ".log");
        return query.output.contains("package:");
    }

    private static boolean pmCommandSucceeded(PmCommandResult command) {
        String normalized = command.output.toLowerCase(Locale.ROOT);
        return command.exitCode == 0
                && !normalized.contains("failure [")
                && !normalized.contains("install_failed_")
                && !normalized.contains("error:");
    }

    /**
     * Red Dead-only split installation through PackageInstaller sessions.
     * Android 12's package-manager shell exposes install-create/write/commit,
     * not the legacy install-multiple command.
     *
     * The APK staging filenames are deliberately the package split filenames
     * (base.apk, split_config....apk), matching pm install-write's split name.
     */
    private static PmCommandResult redDeadInstallCommand(
            List<String> stagedApks,
            boolean replace,
            File stagingRoot,
            String logPrefix) throws Exception {
        List<String> createCommand = new ArrayList<>();
        createCommand.add("/system/bin/pm");
        createCommand.add("install-create");
        if (replace) createCommand.add("-r");

        PmCommandResult created = runRedDeadPmCommand(
                createCommand, stagingRoot, logPrefix + "_create.log");
        StringBuilder output = new StringBuilder(created.output);
        if (!pmCommandSucceeded(created)) {
            return new PmCommandResult(created.exitCode, output.toString());
        }

        java.util.regex.Matcher sessionMatch = Pattern.compile(
                "(?i)created install session\\s*\\[(\\d+)\\]")
                .matcher(created.output);
        if (!sessionMatch.find()) {
            return new PmCommandResult(
                    1, output + "\nCould not parse PackageInstaller session id.");
        }
        String sessionId = sessionMatch.group(1);
        boolean committed = false;
        try {
            Set<String> splitNames = new HashSet<>();
            for (int index = 0; index < stagedApks.size(); index++) {
                File apk = new File(stagedApks.get(index)).getCanonicalFile();
                String splitName = apk.getName();
                if (!splitName.matches("(?i)[A-Za-z0-9._-]+\\.apk")) {
                    throw new SecurityException("Invalid Red Dead APK split filename: " + splitName);
                }
                if (!splitNames.add(splitName.toLowerCase(Locale.ROOT))) {
                    throw new IllegalArgumentException("Duplicate Red Dead APK split filename: " + splitName);
                }
                if (!apk.isFile() || apk.length() <= 0) {
                    throw new IllegalArgumentException("Red Dead APK split is missing or empty: " + splitName);
                }

                List<String> writeCommand = new ArrayList<>();
                writeCommand.add("/system/bin/pm");
                writeCommand.add("install-write");
                writeCommand.add("-S");
                writeCommand.add(Long.toString(apk.length()));
                writeCommand.add(sessionId);
                writeCommand.add(splitName);
                writeCommand.add(apk.getAbsolutePath());

                PmCommandResult written = runRedDeadPmCommand(
                        writeCommand,
                        stagingRoot,
                        logPrefix + "_write_" + String.format(Locale.ROOT, "%02d", index + 1) + ".log");
                output.append("\n[install-write ").append(splitName).append("]\n")
                        .append(written.output);
                if (!pmCommandSucceeded(written)) {
                    return new PmCommandResult(written.exitCode, output.toString());
                }
            }

            PmCommandResult commit = runRedDeadPmCommand(
                    java.util.Arrays.asList(
                            "/system/bin/pm", "install-commit", sessionId),
                    stagingRoot,
                    logPrefix + "_commit.log");
            output.append("\n[install-commit ").append(sessionId).append("]\\n")
                    .append(commit.output);
            committed = pmCommandSucceeded(commit);
            return new PmCommandResult(commit.exitCode, output.toString());
        } finally {
            if (!committed) {
                try {
                    runRedDeadPmCommand(
                            java.util.Arrays.asList(
                                    "/system/bin/pm", "install-abandon", sessionId),
                            stagingRoot,
                            logPrefix + "_abandon.log");
                } catch (Exception abandonError) {
                    android.util.Log.w(
                            "KafiaNetBridge",
                            "Could not abandon failed Red Dead install session " + sessionId,
                            abandonError);
                }
            }
        }
    }

    /**
     * Red Dead-only install entry point. If Android reports a signing-certificate
     * conflict, this method removes only com.netflix.NGP.Kamo and retries cleanly.
     * It does not preserve old app data because the owner chose a clean install.
     */
    @Override
    public String installRedDeadPackages(
            String installId, String[] apkPaths, boolean replace, String packageName) {
        JSONObject result = new JSONObject();
        File stagingRoot = null;
        boolean cleanInstallPerformed = false;
        try {
            if (!RED_DEAD_PACKAGE_NAME.equals(packageName)) {
                throw new SecurityException("Red Dead install endpoint only accepts " + RED_DEAD_PACKAGE_NAME);
            }
            if (installId == null || !INSTALL_ID_PATTERN.matcher(installId).matches()) {
                throw new SecurityException("Invalid Red Dead install session id");
            }
            File installBase = new File("/data/local/tmp/cnplayhub_install").getCanonicalFile();
            stagingRoot = new File(installBase, installId).getCanonicalFile();
            if (!installBase.equals(stagingRoot.getParentFile()) || !stagingRoot.isDirectory()) {
                throw new SecurityException("Red Dead install staging directory is invalid");
            }
            if (apkPaths == null || apkPaths.length < 1 || apkPaths.length > 32) {
                throw new IllegalArgumentException("Expected between 1 and 32 Red Dead APK files");
            }

            List<String> stagedApks = new ArrayList<>();
            for (String rawPath : apkPaths) {
                if (rawPath == null || rawPath.trim().isEmpty()) {
                    throw new IllegalArgumentException("A Red Dead APK path is empty");
                }
                File apk = new File(rawPath).getCanonicalFile();
                if (!stagingRoot.equals(apk.getParentFile())
                        || !apk.isFile()
                        || apk.length() <= 0
                        || !apk.getName().toLowerCase(Locale.ROOT).endsWith(".apk")) {
                    throw new SecurityException(
                            "Red Dead APK is outside the private install staging directory: " + rawPath);
                }
                stagedApks.add(apk.getAbsolutePath());
            }

            PmCommandResult install = redDeadInstallCommand(
                    stagedApks, replace, stagingRoot, "red_dead_pm_install_first");
            String normalized = install.output.toLowerCase(Locale.ROOT);
            boolean success = pmCommandSucceeded(install);

            if (!success && redDeadSignatureConflict(install.output)) {
                // Never uninstall on a generic install failure. First confirm that this exact
                // Red Dead package is present, then remove only this package (and its local data).
                if (isRedDeadPackageInstalled(stagingRoot, "before_clean")) {
                    PmCommandResult uninstall = runRedDeadPmCommand(
                            java.util.Arrays.asList("/system/bin/pm", "uninstall", RED_DEAD_PACKAGE_NAME),
                            stagingRoot,
                            "red_dead_pm_uninstall.log");
                    String uninstallText = uninstall.output.toLowerCase(Locale.ROOT);
                    if (uninstall.exitCode != 0 || !uninstallText.contains("success")) {
                        throw new IllegalStateException(
                                "Signature mismatch found, but Red Dead-only clean uninstall failed: "
                                        + uninstall.output);
                    }
                    if (isRedDeadPackageInstalled(stagingRoot, "after_clean")) {
                        throw new IllegalStateException(
                                "Red Dead package still appears installed after the clean uninstall.");
                    }

                    cleanInstallPerformed = true;
                    install = redDeadInstallCommand(
                            stagedApks, false, stagingRoot, "red_dead_pm_install_clean");
                    normalized = install.output.toLowerCase(Locale.ROOT);
                    success = pmCommandSucceeded(install);
                }
            }

            boolean packageVerified = success && isRedDeadPackageInstalled(stagingRoot, "after_install");
            success = success && packageVerified;
            result.put("success", success);
            result.put("exitCode", install.exitCode);
            result.put("output", install.output);
            result.put("installId", installId);
            result.put("packageName", RED_DEAD_PACKAGE_NAME);
            result.put("cleanInstallPerformed", cleanInstallPerformed);
            result.put("packagePathVerified", packageVerified);
            android.util.Log.i("KafiaNetBridge",
                    "Red Dead-only Package Manager install completed; success=" + success
                            + ", cleanInstall=" + cleanInstallPerformed
                            + ", files=" + stagedApks.size()
                            + ", exitCode=" + install.exitCode);
        } catch (Throwable failure) {
            try {
                result.put("success", false);
                result.put("exitCode", -1);
                result.put("packageName", RED_DEAD_PACKAGE_NAME);
                result.put("cleanInstallPerformed", cleanInstallPerformed);
                result.put("error", failure.toString());
            } catch (Exception ignored) {
            }
            android.util.Log.e("KafiaNetBridge", "Red Dead-only Package Manager install failed", failure);
        } finally {
            deleteInstallTree(stagingRoot);
        }
        return result.toString();
    }

    private File checkedDestination(String path) throws Exception {
        if (path == null || path.trim().isEmpty()) {
            throw new IllegalArgumentException("Destination path is empty");
        }
        File requested = new File(path);
        if (!requested.isAbsolute()) {
            throw new SecurityException("Destination path must be absolute");
        }
        // Do not restrict the user-selected destination to Android/data or
        // compare it with a package-specific hard-coded game path.
        return requested.getCanonicalFile();
    }

    @Override
    public String getCopyStatus(String jobId) {
        CopyJob job = jobs.get(jobId);
        if (job == null) return "{\"state\":\"missing\",\"success\":false}";
        return job.toJson().toString();
    }

    @Override
    public void cancelCopy(String jobId) {
        CopyJob job = jobs.get(jobId);
        if (job != null) {
            job.cancelled.set(true);
            if ("running".equals(job.state)) job.state = "cancelled";
        }
    }

    private File checkedRelativeDestination(String destination, String relativePath)
            throws Exception {
        File root = checkedDestination(destination);
        String[] segments = validatedRelativeSegments(relativePath);
        File current = root;
        for (int i = 0; i < segments.length - 1; i++) {
            File next = new File(current, segments[i]);
            if (!next.exists()) {
                try {
                    Os.mkdir(next.getAbsolutePath(), 0775);
                } catch (ErrnoException error) {
                    if (error.errno != OsConstants.EEXIST) throw error;
                }
            }
            if (!next.isDirectory()) {
                throw new java.io.IOException("Destination parent is not a directory: " + next);
            }
            current = next;
        }
        return new File(current, segments[segments.length - 1]).getAbsoluteFile();
    }

    private String[] validatedRelativeSegments(String relativePath) {
        String relative = relativePath == null ? "" : relativePath.replace('\\', '/');
        if (relative.isEmpty() || relative.startsWith("/") || relative.contains(":")
                || relative.indexOf('\0') >= 0) {
            throw new SecurityException("Invalid relative destination path");
        }
        String[] segments = relative.split("/", -1);
        for (String segment : segments) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) {
                throw new SecurityException("Unsafe relative destination path");
            }
        }
        return segments;
    }

    private File resolveRelativeDestination(File root, String relativePath) {
        String[] segments = validatedRelativeSegments(relativePath);
        File current = root;
        for (String segment : segments) current = new File(current, segment);
        return current.getAbsoluteFile();
    }

    private static boolean isExplicitPermissionFailure(Throwable error) {
        Throwable current = error;
        while (current != null) {
            if (current instanceof ErrnoException) {
                int errno = ((ErrnoException) current).errno;
                if (errno == OsConstants.EACCES || errno == OsConstants.EPERM) return true;
            }
            String message = String.valueOf(current.getMessage()).toLowerCase(java.util.Locale.ROOT);
            if (message.contains("permission denied") || message.contains("operation not permitted")
                    || message.contains("eacces") || message.contains("errno 13")
                    || message.contains("eperm") || message.contains("errno 1")) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    private static String describeWriteFailure(Throwable error) {
        String detail = String.valueOf(error);
        if (isExplicitPermissionFailure(error)) {
            return "KAFIANET_SHIZUKU_DESTINATION_WRITE_DENIED: " + detail;
        }
        return detail;
    }

    @Override
    public String checkDirectStreamFiles(String jobId, String destination, String filesJson) {
        JSONObject result = new JSONObject();
        JSONArray skipped = new JSONArray();
        long skippedBytes = 0L;
        int skippedCount = 0;
        try {
            CopyJob job = jobs.get(jobId);
            if (job == null || !"running".equals(job.state) || job.cancelled.get()) {
                throw new IllegalStateException("Direct stream job is not running");
            }
            File syncRoot = checkedDestination(destination);
            JSONArray files = new JSONArray(filesJson == null ? "[]" : filesJson);
            for (int index = 0; index < files.length(); index++) {
                JSONObject item = files.getJSONObject(index);
                String relativePath = item.getString("path");
                long expectedSize = item.getLong("size");
                long modifiedTimeMs = item.getLong("modifiedMs");
                if (expectedSize < 0 || modifiedTimeMs < 0) {
                    throw new IllegalArgumentException("Invalid source file metadata");
                }

                File target = resolveRelativeDestination(syncRoot, relativePath);
                boolean matches = false;
                try {
                    StructStat stat = Os.lstat(target.getAbsolutePath());
                    matches = OsConstants.S_ISREG(stat.st_mode)
                            && stat.st_size == expectedSize
                            && stat.st_mtime == (modifiedTimeMs / 1000L);
                } catch (ErrnoException error) {
                    if (error.errno != OsConstants.ENOENT
                            && error.errno != OsConstants.ENOTDIR
                            && error.errno != OsConstants.EACCES
                            && error.errno != OsConstants.EPERM) {
                        throw error;
                    }
                    // If metadata cannot be inspected, do not skip the file.
                    // Let the actual writer report a precise EACCES/EPERM if it
                    // also cannot create or replace the destination file.
                }

                if (matches) {
                    synchronized (job) {
                        if (job.completedPaths.add(relativePath)) {
                            job.copiedFiles++;
                            job.copiedBytes += expectedSize;
                            job.skippedFiles++;
                            job.skippedBytes += expectedSize;
                            skippedCount++;
                            skippedBytes += expectedSize;
                            skipped.put(relativePath);
                        }
                    }
                }
            }
            result.put("ok", true);
            result.put("skipped", skipped);
            result.put("skippedFiles", skippedCount);
            result.put("skippedBytes", skippedBytes);
        } catch (Throwable error) {
            result = new JSONObject();
            try {
                result.put("ok", false);
                result.put("error", error.toString());
            } catch (Exception ignored) {
            }
            android.util.Log.e("KafiaNetBridge", "Direct-stream sync check failed", error);
        }
        return result.toString();
    }

    @Override
    public String getLastStartError() {
        return lastStartError;
    }

    @Override
    public boolean beginDirectStreamJob(
            String jobId, String destination, long totalBytes, int totalFiles) {
        try {
            if (jobId == null || jobId.isEmpty() || totalBytes < 0 || totalFiles < 0) {
                return false;
            }
            CopyJob existing = jobs.get(jobId);
            if (existing != null && "running".equals(existing.state)) return false;

            // Register the job without probing or pre-validating the selected
            // destination. Actual filesystem errors are reported by the writer.
            checkedDestination(destination);

            CopyJob job = new CopyJob();
            job.totalBytes = totalBytes;
            job.totalFiles = totalFiles;
            job.state = "running";
            jobs.put(jobId, job);
            return true;
        } catch (Throwable error) {
            android.util.Log.e("KafiaNetBridge", "Could not begin direct stream job", error);
            return false;
        }
    }

    @Override
    public boolean startDirectStreamFile(
            String jobId,
            String fileId,
            String destination,
            String relativePath,
            long expectedSize,
            long modifiedTime,
            ParcelFileDescriptor source) {
        lastStartError = "";
        ParcelFileDescriptor reader = null;
        try {
            if (source == null || jobId == null || fileId == null
                    || fileId.isEmpty() || expectedSize < 0) {
                return false;
            }
            CopyJob job = jobs.get(jobId);
            if (job == null || !"running".equals(job.state) || job.cancelled.get()) {
                return false;
            }
            if (streamFiles.containsKey(fileId)) return false;

            File target = checkedRelativeDestination(destination, relativePath);
            File parent = target.getParentFile();
            if (parent == null || !parent.isDirectory()) {
                lastStartError = "KAFIANET_SHIZUKU_FILE_START_FAILED: destination parent is missing";
                return false;
            }
            synchronized (job) {
                if (job.completedPaths.contains(relativePath)) {
                    lastStartError = "KAFIANET_SHIZUKU_FILE_ALREADY_COMPLETE: " + relativePath;
                    return false;
                }
            }

            reader = ParcelFileDescriptor.dup(source.getFileDescriptor());
            StreamFileJob stream = new StreamFileJob();
            stream.state = "running";
            streamFiles.put(fileId, stream);
            final ParcelFileDescriptor inputDescriptor = reader;
            reader = null;

            Thread worker = new Thread(() -> {
                File temporary = null;
                try (ParcelFileDescriptor.AutoCloseInputStream input =
                             new ParcelFileDescriptor.AutoCloseInputStream(inputDescriptor)) {
                    if (job.cancelled.get()) throw new InterruptedException("cancelled");

                    String safeId = fileId.replaceAll("[^A-Za-z0-9_-]", "");
                    temporary = new File(
                            parent,
                            "." + target.getName() + ".kafianet-" + safeId + ".part"
                    );
                    if (temporary.exists() && !temporary.delete()) {
                        throw new java.io.IOException("Cannot clear previous temporary file");
                    }

                    byte[] buffer = new byte[4 * 1024 * 1024];
                    long written = 0;
                    try (FileOutputStream output = new FileOutputStream(temporary, false)) {
                        int count;
                        while ((count = input.read(buffer)) >= 0) {
                            if (job.cancelled.get()) {
                                throw new InterruptedException("cancelled");
                            }
                            if (count == 0) continue;
                            if (written + count > expectedSize) {
                                throw new java.io.IOException("Stream exceeded expected file size");
                            }
                            output.write(buffer, 0, count);
                            written += count;
                            synchronized (job) {
                                job.copiedBytes = Math.min(
                                        job.totalBytes,
                                        job.copiedBytes + count
                                );
                            }
                        }
                        output.flush();
                    }

                    // Count bytes while receiving; never re-read the destination file for size verification.
                    if (written != expectedSize) {
                        throw new java.io.IOException(
                                "Size verification failed: expected " + expectedSize
                                        + ", received " + written
                        );
                    }
                    if (job.cancelled.get()) {
                        throw new InterruptedException("cancelled");
                    }

                    // Write beside the final file, then atomically replace it.
                    // This avoids opening an existing read-only Custom.ini or PAK in-place.
                    Os.rename(
                            temporary.getAbsolutePath(),
                            target.getAbsolutePath()
                    );
                    temporary = null;
                    if (modifiedTime > 0) target.setLastModified(modifiedTime);

                    synchronized (job) {
                        if (!job.completedPaths.add(relativePath)) {
                            throw new IllegalStateException("Direct-stream path was already counted: " + relativePath);
                        }
                        job.copiedFiles++;
                    }
                    stream.state = "complete";
                } catch (Throwable error) {
                    stream.error = describeWriteFailure(error);
                    stream.state = job.cancelled.get() ? "cancelled" : "failed";
                    job.error = stream.error;
                    job.state = stream.state;
                    android.util.Log.e(
                            "KafiaNetBridge",
                            "Direct stream file failed: " + relativePath,
                            error
                    );
                } finally {
                    if (temporary != null && temporary.exists() && !temporary.delete()) {
                        android.util.Log.w(
                                "KafiaNetBridge",
                                "Could not remove partial direct-stream file: " + temporary
                        );
                    }
                    stream.completed.countDown();
                }
            }, "KafiaNet-Direct-Stream-" + fileId);
            worker.setDaemon(true);
            worker.start();
            return true;
        } catch (Throwable error) {
            lastStartError = describeWriteFailure(error);
            android.util.Log.e("KafiaNetBridge", "Could not start direct stream file", error);
            if (reader != null) {
                try { reader.close(); } catch (Exception ignored) { }
            }
            return false;
        } finally {
            if (source != null) {
                try { source.close(); } catch (Exception ignored) { }
            }
        }
    }

    @Override
    public String getDirectStreamFileStatus(String fileId) {
        StreamFileJob stream = streamFiles.get(fileId);
        if (stream == null) return "{\"state\":\"missing\",\"error\":\"stream not found\"}";
        try {
            // Block until the writer commits this file; avoid polling delays for thousands of small files.
            if (!stream.completed.await(6L, TimeUnit.HOURS)) {
                return "{\"state\":\"failed\",\"error\":\"Timed out waiting for the destination writer\"}";
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            return "{\"state\":\"failed\",\"error\":\"Interrupted while waiting for destination writer\"}";
        }
        String result = stream.toJson().toString();
        if ("complete".equals(stream.state) || "failed".equals(stream.state)
                || "cancelled".equals(stream.state)) {
            streamFiles.remove(fileId, stream);
        }
        return result;
    }

    @Override
    public void finishDirectStreamJob(String jobId) {
        CopyJob job = jobs.get(jobId);
        if (job == null) throw new IllegalStateException("Direct stream job not found");
        synchronized (job) {
            if (job.cancelled.get()) {
                job.state = "cancelled";
                job.error = "cancelled";
            } else if (job.state.equals("failed")) {
                // Preserve the first concrete file error.
            } else if (job.copiedFiles != job.totalFiles || job.copiedBytes != job.totalBytes) {
                job.state = "failed";
                job.error = "Direct stream incomplete: "
                        + job.copiedFiles + "/" + job.totalFiles + " files, "
                        + job.copiedBytes + "/" + job.totalBytes + " bytes";
            } else {
                job.state = "complete";
                job.error = "";
            }
        }
    }

    @Override
    public void destroy() {
        for (CopyJob job : jobs.values()) job.cancelled.set(true);
        System.exit(0);
    }
}
