package app.snipsave;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import org.json.JSONObject;

import java.io.IOException;
import java.net.HttpURLConnection;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/** Keeps downloads going with the app in the background, then saves each to the gallery. */
public class DownloadService extends Service {
    interface Listener { void saved(String id, Gallery.Saved file); }

    /** The app's page and the copied-link card; each knows its own downloads. */
    static final Set<Listener> listeners = ConcurrentHashMap.newKeySet();
    private static final String CHANNEL = "downloads";
    private static final int NOTICE = 1;
    private static final Set<String> active = ConcurrentHashMap.newKeySet();
    private final Handler main = new Handler(Looper.getMainLooper());
    private PowerManager.WakeLock wake;
    private int lastStart;

    static boolean busy() { return !active.isEmpty(); }

    static void track(Context context, String id) {
        context.startForegroundService(new Intent(context, DownloadService.class).putExtra("id", id));
    }

    @Override public void onCreate() {
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW);
        getSystemService(NotificationManager.class).createNotificationChannel(channel);
        wake = getSystemService(PowerManager.class).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "snipsave:download");
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        lastStart = startId;
        startForeground(NOTICE, notice("Starting", -1), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        String id = intent == null ? null : intent.getStringExtra("id");
        if (id != null && active.add(id)) {
            wake.acquire(3 * 60 * 60 * 1000L);
            new Thread(() -> follow(id)).start();
        } else if (active.isEmpty()) {
            stopSelf(startId);
        }
        return START_NOT_STICKY;
    }

    private void follow(String id) {
        Gallery.Saved file = null;
        boolean finished = false;
        try {
            int misses = 0;
            while (true) {
                JSONObject job;
                try {
                    HttpURLConnection connection = Engine.open("/api/jobs/" + id);
                    if (connection.getResponseCode() != 200) return;
                    job = new JSONObject(Engine.read(connection.getInputStream()));
                    misses = 0;
                } catch (IOException unreachable) {
                    if (++misses > 10) return;
                    Thread.sleep(1000);
                    continue;
                }
                String status = job.getString("status");
                if (status.equals("done")) {
                    finished = true;
                    HttpURLConnection connection = Engine.open("/api/jobs/" + id + "/file");
                    file = Gallery.save(this, job.getString("filename"), connection.getInputStream());
                    return;
                }
                if (status.equals("error") || status.equals("cancelled")) return;
                double progress = job.optDouble("progress", -1);
                getSystemService(NotificationManager.class).notify(NOTICE,
                        notice(job.getString("stage"), Double.isNaN(progress) ? -1 : (int) (progress * 100)));
                Thread.sleep(800);
            }
        } catch (Exception failed) {
            Log.w("Snipsave", "Could not save the download", failed);
        } finally {
            Gallery.Saved result = file;
            boolean tell = finished;
            main.post(() -> {
                if (tell) for (Listener listener : listeners) listener.saved(id, result);
                active.remove(id);
                if (active.isEmpty()) {
                    if (wake.isHeld()) wake.release();
                    stopSelf(lastStart);
                }
            });
        }
    }

    private Notification notice(String text, int percent) {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_download)
                .setContentTitle(active.size() > 1 ? active.size() + " downloads" : "Snipsave")
                .setContentText(percent >= 0 ? text + " " + percent + "%" : text)
                .setProgress(100, Math.max(percent, 0), percent < 0)
                .setOnlyAlertOnce(true).setOngoing(true).setContentIntent(open).build();
    }

    @Override public void onDestroy() { while (wake.isHeld()) wake.release(); }
    @Override public IBinder onBind(Intent intent) { return null; }
}
