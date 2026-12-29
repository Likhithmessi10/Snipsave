package app.snipsave;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.util.Log;

/** Looks for a new version once a day, even when the app isn't open, and announces each one once. */
public class UpdateJob extends JobService {
    private static final int JOB = 1, NOTICE = 2;
    private static final String CHANNEL = "updates";

    static void schedule(Context context) {
        JobScheduler scheduler = context.getSystemService(JobScheduler.class);
        if (scheduler.getPendingJob(JOB) != null) return;
        scheduler.schedule(new JobInfo.Builder(JOB, new ComponentName(context, UpdateJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(24 * 60 * 60 * 1000L)
                .setPersisted(true).build());
    }

    static void clearNotice(Context context) {
        context.getSystemService(NotificationManager.class).cancel(NOTICE);
    }

    @Override public boolean onStartJob(JobParameters job) {
        new Thread(() -> {
            try {
                Updater.Release release = Updater.check();
                SharedPreferences seen = getSharedPreferences("updates", MODE_PRIVATE);
                NotificationManager notices = getSystemService(NotificationManager.class);
                if (release != null && notices.areNotificationsEnabled() && seen.getInt("announced", 0) < release.code) {
                    announce(notices, release);
                    seen.edit().putInt("announced", release.code).apply();
                }
            } catch (Exception offline) {
                Log.i("Snipsave", "No update check today: " + offline);
            }
            jobFinished(job, false);
        }).start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters job) { return false; }

    private void announce(NotificationManager notices, Updater.Release release) {
        notices.createNotificationChannel(new NotificationChannel(CHANNEL, "App updates", NotificationManager.IMPORTANCE_DEFAULT));
        String text = release.notes.isEmpty() ? "Tap to update" : release.notes;
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        notices.notify(NOTICE, new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_download)
                .setContentTitle("Snipsave " + release.version + " is ready")
                .setContentText(text).setStyle(new Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true).setContentIntent(open).build());
    }
}
