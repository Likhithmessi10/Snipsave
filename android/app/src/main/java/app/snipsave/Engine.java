package app.snipsave;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.net.Uri;
import android.util.Log;

import com.yausername.ffmpeg.FFmpeg;
import com.yausername.youtubedl_android.YoutubeDL;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.SecureRandom;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** Runs the Python download engine as a child process and talks to it on 127.0.0.1. */
final class Engine {
    private static final String TAG = "Snipsave";
    private static Process process;
    private static int port;
    static final String TOKEN = token();

    private Engine() {}

    private static String token() {
        byte[] bytes = new byte[24];
        new SecureRandom().nextBytes(bytes);
        StringBuilder text = new StringBuilder();
        for (byte b : bytes) text.append(String.format("%02x", b));
        return text.toString();
    }

    static synchronized boolean running() {
        return process != null && process.isAlive();
    }

    /** Blocks until the engine answers; returns its address. */
    static synchronized String start(Context context) throws Exception {
        if (running()) return address();
        Context app = context.getApplicationContext();
        YoutubeDL.getInstance().init(app);   // unpacks Python on first launch
        FFmpeg.getInstance().init(app);
        File code = unpack(app);

        File packages = new File(app.getNoBackupFilesDir(), "youtubedl-android/packages");
        File python = new File(packages, "python/usr");
        String programs = app.getApplicationInfo().nativeLibraryDir;
        ProcessBuilder builder = new ProcessBuilder(programs + "/libpython.so", "-u", new File(code, "phone_server.py").getPath());
        builder.directory(code);
        Map<String, String> env = builder.environment();
        env.put("LD_LIBRARY_PATH", new File(python, "lib") + ":" + new File(packages, "ffmpeg/usr/lib"));
        env.put("SSL_CERT_FILE", new File(python, "etc/tls/cert.pem").getPath());
        env.put("PYTHONHOME", python.getPath());
        env.put("PYTHONUTF8", "1");
        env.put("PYTHONUNBUFFERED", "1");
        env.put("HOME", app.getFilesDir().getPath());
        env.put("TMPDIR", app.getCacheDir().getPath());
        env.put("XDG_CACHE_HOME", app.getCacheDir().getPath());
        env.put("PATH", System.getenv("PATH") + ":" + programs);
        env.put("FFMPEG", programs + "/libffmpeg.so");
        env.put("OLD_FFMPEG", "1");
        env.put("QUICKJS", programs + "/libqjs.so");
        env.put("DATA_DIR", new File(app.getCacheDir(), "downloads").getPath());
        env.put("UPDATE_DIR", new File(app.getFilesDir(), "updates").getPath());
        env.put("KEEP_MINUTES", "10");
        env.put("MAX_QUEUE", "60");
        env.put("APP_TOKEN", TOKEN);
        builder.redirectErrorStream(true);
        process = builder.start();

        BufferedReader output = new BufferedReader(new InputStreamReader(process.getInputStream(), StandardCharsets.UTF_8));
        StringBuilder log = new StringBuilder();
        String line;
        while ((line = output.readLine()) != null) {
            Log.i(TAG, line);
            if (line.startsWith("READY ")) {
                port = Integer.parseInt(line.split(" ")[1]);
                Thread drain = new Thread(() -> {
                    try {
                        String next;
                        while ((next = output.readLine()) != null) Log.i(TAG, next);
                    } catch (IOException ignored) { /* the process ended */ }
                });
                drain.setDaemon(true);
                drain.start();
                return address();
            }
            log.append(line).append('\n');
        }
        throw new IOException("The download engine stopped.\n" + log.substring(Math.max(0, log.length() - 600)));
    }

    static String address() { return "http://127.0.0.1:" + port; }

    static HttpURLConnection open(String path) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(address() + path).openConnection();
        connection.setRequestProperty("Cookie", "app=" + TOKEN);
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(60000);
        return connection;
    }

    /** Gives the engine a saved file to work on. Returns {"file", what it is} or {"reason", why not}. */
    static String[] handOver(Context context, Uri uri, String name) {
        try (AssetFileDescriptor file = context.getContentResolver().openAssetFileDescriptor(uri, "r")) {
            if (file == null) throw new IOException("Nothing there");
            HttpURLConnection connection = open("/api/files?name=" + Uri.encode(name));
            connection.setRequestMethod("POST");
            connection.setDoOutput(true);
            connection.setFixedLengthStreamingMode(file.getLength());
            connection.setReadTimeout(180000);
            IOException broken = null;
            try (InputStream in = file.createInputStream(); OutputStream out = connection.getOutputStream()) {
                byte[] buffer = new byte[256 * 1024];
                int count;
                while ((count = in.read(buffer)) > 0) out.write(buffer, 0, count);
            } catch (IOException refused) { broken = refused; }   // the engine may say why
            int status;
            try { status = connection.getResponseCode(); } catch (IOException silent) { throw broken != null ? broken : silent; }
            if (status == 200) return new String[]{"file", read(connection.getInputStream())};
            return new String[]{"reason", new JSONObject(read(connection.getErrorStream())).optString("detail")};
        } catch (Exception failed) {
            Log.w(TAG, "Could not open the file", failed);
            return new String[]{"reason", ""};
        }
    }

    static String read(InputStream in) throws IOException {
        try (InputStream input = in) {
            return new String(input.readAllBytes(), StandardCharsets.UTF_8);
        }
    }

    private static File unpack(Context app) throws IOException {
        String wanted = read(app.getAssets().open("engine.id"));
        File target = new File(app.getFilesDir(), "engine");
        File marker = new File(target, "engine.id");
        if (marker.exists() && wanted.equals(new String(Files.readAllBytes(marker.toPath()), StandardCharsets.UTF_8))) return target;
        delete(target);
        String root = target.getCanonicalPath() + File.separator;
        try (ZipInputStream zip = new ZipInputStream(app.getAssets().open("engine.zip"))) {
            ZipEntry entry;
            while ((entry = zip.getNextEntry()) != null) {
                File file = new File(target, entry.getName());
                if (!file.getCanonicalPath().startsWith(root)) throw new IOException("Bad entry " + entry.getName());
                Files.createDirectories(file.getParentFile().toPath());
                Files.copy(zip, file.toPath());
            }
        }
        try (FileOutputStream out = new FileOutputStream(marker)) { out.write(wanted.getBytes(StandardCharsets.UTF_8)); }
        return target;
    }

    private static void delete(File file) {
        File[] children = file.listFiles();
        if (children != null) for (File child : children) delete(child);
        file.delete();
    }
}
