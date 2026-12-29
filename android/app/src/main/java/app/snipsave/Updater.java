package app.snipsave;

import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;

import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/** Finds newer versions published on GitHub, downloads them and hands them to Android to install. */
final class Updater {
    static final String INSTALL_RESULT = "app.snipsave.INSTALL_RESULT";

    static final class Release {
        final int code;
        final String version, notes, url, sha256;
        final long size;
        Release(JSONObject about, JSONObject file) throws Exception {
            code = about.getInt("versionCode");
            version = about.getString("version");
            notes = about.optString("notes");
            url = file.getString("url");
            sha256 = file.getString("sha256");
            size = file.getLong("size");
        }
    }

    interface Progress { void percent(int value); }

    private Updater() {}

    /** The newest release if it is newer than this app and runs on this phone, else null. */
    static Release check() throws Exception {
        HttpURLConnection connection = open(BuildConfig.UPDATE_URL);
        try {
            if (connection.getResponseCode() == 404) return null;   // nothing published yet
            JSONObject about = new JSONObject(Engine.read(connection.getInputStream()));
            if (about.getInt("versionCode") <= BuildConfig.VERSION_CODE) return null;
            JSONObject files = about.getJSONObject("files");
            for (String abi : Build.SUPPORTED_ABIS) if (files.has(abi)) return new Release(about, files.getJSONObject(abi));
            return null;
        } finally {
            connection.disconnect();
        }
    }

    /** Downloads into an install session, checks the file, then asks Android to install it. */
    static void install(Context context, Release release, Progress progress) throws Exception {
        PackageInstaller installer = context.getPackageManager().getPackageInstaller();
        for (PackageInstaller.SessionInfo old : installer.getMySessions()) {
            try { installer.abandonSession(old.getSessionId()); } catch (SecurityException finished) { /* already gone */ }
        }
        PackageInstaller.SessionParams params = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        params.setAppPackageName(context.getPackageName());
        params.setSize(release.size);
        int id = installer.createSession(params);
        try (PackageInstaller.Session session = installer.openSession(id)) {
            HttpURLConnection connection = open(release.url);
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            long done = 0;
            try (InputStream in = connection.getInputStream(); OutputStream out = session.openWrite("app", 0, release.size)) {
                byte[] buffer = new byte[128 * 1024];
                int count, last = -1;
                while ((count = in.read(buffer)) > 0) {
                    out.write(buffer, 0, count);
                    digest.update(buffer, 0, count);
                    done += count;
                    int percent = (int) (done * 100 / release.size);
                    if (percent != last) progress.percent(last = percent);
                }
                session.fsync(out);
            } finally {
                connection.disconnect();
            }
            StringBuilder actual = new StringBuilder();
            for (byte b : digest.digest()) actual.append(String.format("%02x", b));
            if (!actual.toString().equalsIgnoreCase(release.sha256)) throw new IOException("The update arrived damaged");
            Intent result = new Intent(INSTALL_RESULT).setPackage(context.getPackageName());
            // Android fills in the outcome, so the intent has to stay changeable.
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
            session.commit(PendingIntent.getBroadcast(context, id, result, flags).getIntentSender());
        } catch (Exception failed) {
            try { installer.abandonSession(id); } catch (RuntimeException gone) { /* already closed */ }
            throw failed;
        }
    }

    private static HttpURLConnection open(String address) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(30000);
        connection.setUseCaches(false);
        return connection;
    }
}
