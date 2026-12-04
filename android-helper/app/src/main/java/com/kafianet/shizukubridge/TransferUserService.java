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

    @Override
    public String stageDriverBundle(
            String installId,
            String packageName,
            String driverZipPath,
            String configJson
    ) {
        JSONObject result = new JSONObject();
        try {
            if (installId == null || !INSTALL_ID_PATTERN.matcher(installId).matches()) {
                throw new SecurityException("Invalid Red Dead driver staging session id");
            }
            if (!"com.netflix.NGP.Kamo".equals(packageName)) {
                throw new SecurityException("This driver staging RPC is restricted to the Red Dead package");
            }
            if (configJson == null || configJson.length() < 2 || configJson.length() > 16384) {
                throw new IllegalArgumentException("Invalid Red Dead driver configuration size");
            }

            File installBase = new File("/data/local/tmp/cnplayhub_install").getCanonicalFile();
            File stagingRoot = new File(installBase, installId).getCanonicalFile();
            if (!installBase.equals(stagingRoot.getParentFile()) || !stagingRoot.isDirectory()) {
                throw new SecurityException("Red Dead driver staging root is invalid");
            }
            File sourceZip = new File(driverZipPath).getCanonicalFile();
            if (!stagingRoot.equals(sourceZip.getParentFile())
                    || !"driver.zip".equals(sourceZip.getName())
                    || !sourceZip.isFile()
                    || sourceZip.length() <= 0
                    || sourceZip.length() > 64L * 1024L * 1024L) {
                throw new SecurityException("Driver archive is outside the Red Dead staging area");
            }

            JSONObject config = new JSONObject(configJson);
            String driverId = config.getString("driverId");
            String driverName = config.getString("driverName");
            String expectedDir = "/data/user/0/" + packageName + "/files/turnip/" + driverId;
            if (!driverId.matches("[A-Za-z0-9._-]{1,120}")
                    || !"libvulkan_freedreno.so".equals(driverName)
                    || !expectedDir.equals(config.getString("driverDir"))
                    || !"patch".equals(config.optString("mode", ""))) {
                throw new SecurityException("Red Dead Turnip configuration does not pass validation");
            }

            // Verify that this is a driver ZIP containing the exact Vulkan library
            // expected by the injected ARM64 bootstrap before persisting it.
            boolean hasLibrary = false;
            try (java.util.zip.ZipFile zip = new java.util.zip.ZipFile(sourceZip)) {
                java.util.Enumeration<? extends java.util.zip.ZipEntry> entries = zip.entries();
                while (entries.hasMoreElements()) {
                    String name = entries.nextElement().getName().replace('\\', '/');
                    if (name.endsWith("/libvulkan_freedreno.so")
                            || "libvulkan_freedreno.so".equals(name)) {
                        hasLibrary = true;
                        break;
                    }
                }
            }
            if (!hasLibrary) {
                throw new IllegalArgumentException("Turnip ZIP does not contain libvulkan_freedreno.so");
            }

            java.util.List<String> stagedLocations = new java.util.ArrayList<>();

            // The injected bootstrap checks /data/local/tmp first. Keep this
            // primary candidate and the app-scoped external-storage fallback.
            try {
                File primaryDir = new File("/data/local/tmp/kaosgfx/" + packageName);
                if (!primaryDir.exists() && !primaryDir.mkdirs()) {
                    throw new java.io.IOException("Cannot create primary Turnip staging directory");
                }
                copyDriverBundle(sourceZip, primaryDir, configJson);
                android.system.Os.chmod(primaryDir.getAbsolutePath(), 0777);
                stagedLocations.add(primaryDir.getAbsolutePath());
            } catch (Throwable primaryFailure) {
                android.util.Log.w("KafiaNetBridge", "Primary Turnip staging failed", primaryFailure);
            }

            try {
                File externalDir = new File(
                        "/sdcard/Android/data/" + packageName + "/files/kaosgfx"
                );
                if (!externalDir.exists() && !externalDir.mkdirs()) {
                    throw new java.io.IOException("Cannot create app-scoped Turnip fallback directory");
                }
                copyDriverBundle(sourceZip, externalDir, configJson);
                stagedLocations.add(externalDir.getAbsolutePath());
            } catch (Throwable externalFailure) {
                android.util.Log.w("KafiaNetBridge", "External Turnip staging failed", externalFailure);
            }

            if (stagedLocations.isEmpty()) {
                throw new java.io.IOException("Could not stage Turnip in either Android-accessible location");
            }

            result.put("success", true);
            result.put("packageName", packageName);
            result.put("driverId", driverId);
            result.put("driverName", driverName);
            result.put("stagedLocations", new JSONArray(stagedLocations));
            android.util.Log.i(
                    "KafiaNetBridge",
                    "Red Dead Turnip bundle staged for " + packageName + " at " + stagedLocations
            );
        } catch (Throwable failure) {
            try {
                result.put("success", false);
                result.put("error", failure.toString());
            } catch (Exception ignored) {
            }
            android.util.Log.e("KafiaNetBridge", "Red Dead Turnip staging failed", failure);
        }
        return result.toString();
    }

    private static void copyDriverBundle(
            File sourceZip,
            File destinationDir,
            String configJson
    ) throws Exception {
        File destinationZip = new File(destinationDir, "driver.zip");
        try (FileInputStream input = new FileInputStream(sourceZip);
             FileOutputStream output = new FileOutputStream(destinationZip, false)) {
            byte[] buffer = new byte[64 * 1024];
            int count;
            while ((count = input.read(buffer)) >= 0) {
                if (count > 0) output.write(buffer, 0, count);
            }
            output.getFD().sync();
        }
        File configFile = new File(destinationDir, "kaosgfx_driver_config.json");
        try (FileOutputStream output = new FileOutputStream(configFile, false)) {
            output.write(configJson.getBytes(java.nio.charset.StandardCharsets.UTF_8));
            output.getFD().sync();
        }
        destinationZip.setReadable(true, false);
        configFile.setReadable(true, false);
        destinationZip.setWritable(true, true);
        configFile.setWritable(true, true);
        try {
            android.system.Os.chmod(destinationZip.getAbsolutePath(), 0644);
            android.system.Os.chmod(configFile.getAbsolutePath(), 0644);
            android.system.Os.chmod(destinationDir.getAbsolutePath(), 0755);
        } catch (Throwable chmodFailure) {
            android.util.Log.w("KafiaNetBridge", "Could not chmod staged driver files", chmodFailure);
        }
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
