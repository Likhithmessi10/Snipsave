package app.snipsave;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.BroadcastReceiver;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.CookieManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;

import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.util.Set;

public class MainActivity extends Activity {
    private FrameLayout root;
    private TextView notice;
    private WebView web;
    private View fullscreen;
    private WebChromeClient.CustomViewCallback fullscreenDone;
    private JavaScriptReplyProxy page;
    private String waitingLink;
    private boolean starting;
    private Updater.Release update;
    private long updateChecked;
    private boolean updating, visible, askedToAllow, askedToWatch;
    private final DownloadService.Listener saves = this::saved;
    private Intent confirmInstall;
    private final BroadcastReceiver installResult = new BroadcastReceiver() {
        @Override public void onReceive(Context context, Intent intent) { installed(intent); }
    };

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        notice = new TextView(this);
        notice.setTextColor(getColor(R.color.ink));
        notice.setTextSize(16);
        notice.setLineSpacing(0, 1.3f);
        android.graphics.drawable.Drawable logo = getDrawable(R.drawable.start_logo);
        int side = Math.round(84 * getResources().getDisplayMetrics().density);
        logo.setBounds(0, 0, side, side);
        notice.setCompoundDrawables(null, logo, null, null);
        notice.setCompoundDrawablePadding(side / 4);
        notice.setGravity(Gravity.CENTER);
        notice.setPadding(64, 64, 64, 64);
        root.addView(notice, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER));
        setContentView(root);
        if (state == null) waitingLink = linkIn(getIntent());
        DownloadService.listeners.add(saves);
        getSystemService(android.app.NotificationManager.class).deleteNotificationChannel("float");   // up to 1.5.1
        IntentFilter results = new IntentFilter(Updater.INSTALL_RESULT);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(installResult, results, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(installResult, results, getPackageName() + ".PRIVATE", null);
        try { UpdateJob.schedule(this); }
        catch (RuntimeException refused) { android.util.Log.w("Snipsave", "No daily update check", refused); }
        launch();
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        String link = linkIn(intent);
        if (link == null) return;
        if (page != null) send("type", "shared", "text", link);
        else waitingLink = link;
    }

    @Override protected void onResume() {
        super.onResume();
        // Android may stop the engine while the app is in the background.
        if (web != null && !Engine.running()) launch();
        visible = true;
        if (confirmInstall != null) askToInstall();
        if (askedToAllow) {
            askedToAllow = false;
            if (getPackageManager().canRequestPackageInstalls()) installUpdate();
        }
        CopyService.appInFront(true);
        if (askedToWatch) {
            askedToWatch = false;
            watching(CopyService.on(this));
        } else tellWatch("");
        checkForUpdate();
    }

    @Override protected void onPause() {
        visible = false;
        CopyService.appInFront(false);
        super.onPause();
    }

    /** A light/dark switch keeps the open post: the page restyles itself, and the bars follow here. */
    @Override public void onConfigurationChanged(android.content.res.Configuration config) {
        super.onConfigurationChanged(config);
        int background = getColor(R.color.background);
        getWindow().setBackgroundDrawable(new android.graphics.drawable.ColorDrawable(background));
        getWindow().setStatusBarColor(background);
        getWindow().setNavigationBarColor(background);
        notice.setTextColor(getColor(R.color.ink));
        if (web != null) web.setBackgroundColor(background);
        if (fullscreen == null) setBarIcons();
    }

    private void setBarIcons() {
        boolean dark = (getResources().getConfiguration().uiMode & android.content.res.Configuration.UI_MODE_NIGHT_MASK)
                == android.content.res.Configuration.UI_MODE_NIGHT_YES;
        getWindow().getDecorView().setSystemUiVisibility(dark ? 0
                : View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
    }

    @Override protected void onDestroy() {
        DownloadService.listeners.remove(saves);
        unregisterReceiver(installResult);
        if (web != null) web.destroy();
        super.onDestroy();
    }

    private static String linkIn(Intent intent) {
        return intent != null && Intent.ACTION_SEND.equals(intent.getAction()) ? intent.getStringExtra(Intent.EXTRA_TEXT) : null;
    }

    private static FrameLayout.LayoutParams match() {
        return new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
    }

    private void launch() {
        if (starting) return;
        starting = true;
        page = null;
        if (web != null) { root.removeView(web); web.destroy(); web = null; }
        notice.setOnClickListener(null);
        notice.setText("Getting ready");
        new Thread(() -> {
            try {
                String address = Engine.start(this);
                runOnUiThread(() -> { starting = false; if (!isDestroyed()) show(address); });
            } catch (Throwable failed) {
                android.util.Log.e("Snipsave", "Engine failed to start", failed);
                runOnUiThread(() -> {
                    starting = false;
                    notice.setText("Snipsave couldn't start.\nTap to try again.\n\n" + failed.getMessage());
                    notice.setOnClickListener(view -> launch());
                });
            }
        }).start();
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void show(String address) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            notice.setText("Update \"Android System WebView\" in the Play Store, then open Snipsave again.");
            return;
        }
        web = new WebView(this);
        web.setVisibility(View.INVISIBLE);
        web.setBackgroundColor(getColor(R.color.background));
        web.setVerticalScrollBarEnabled(false);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        CookieManager.getInstance().setCookie(address, "app=" + Engine.TOKEN + "; Path=/; HttpOnly; SameSite=Strict");
        // Only our own page can reach the app; the embedded YouTube player can't.
        WebViewCompat.addWebMessageListener(web, "SnipsaveNative", Set.of(address), (view, message, origin, isMain, reply) -> {
            if (!isMain) return;
            page = reply;
            try { handle(new JSONObject(message.getData())); } catch (JSONException ignored) { /* not ours */ }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                if (request.getUrl().toString().startsWith(address + "/") || !request.isForMainFrame()) return false;
                view(request.getUrl(), null);
                return true;
            }
            @Override public void onPageFinished(WebView view, String url) { view.setVisibility(View.VISIBLE); }
            @Override public boolean onRenderProcessGone(WebView view, android.webkit.RenderProcessGoneDetail detail) {
                launch();
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onShowCustomView(View view, CustomViewCallback done) {
                fullscreen = view;
                fullscreenDone = done;
                root.addView(view, match());
                bars(false);
            }
            @Override public void onHideCustomView() { leaveFullscreen(); }
        });
        root.addView(web, match());
        web.loadUrl(address + "/");
    }

    // ------------------------------------------------------ messages from the page

    private void handle(JSONObject message) throws JSONException {
        switch (message.getString("action")) {
            case "ready":
                if (waitingLink != null) { send("type", "shared", "text", waitingLink); waitingLink = null; }
                offerUpdate();
                tellWatch("");
                break;
            case "watch":
                if (message.getBoolean("on")) askToWatch(); else { CopyService.turnOff(); tellWatch(""); }
                break;
            case "update":
                installUpdate();
                break;
            case "track":
                askToNotify();
                DownloadService.track(this, message.getString("id"));
                break;
            case "image":
                byte[] data = Base64.decode(message.getString("data"), Base64.DEFAULT);
                String id = message.getString("id"), name = message.getString("name");
                new Thread(() -> {
                    Gallery.Saved file = null;
                    try { file = Gallery.save(this, name, new ByteArrayInputStream(data)); }
                    catch (Exception failed) { android.util.Log.w("Snipsave", "Could not save the image", failed); }
                    Gallery.Saved result = file;
                    runOnUiThread(() -> saved(id, result));
                }).start();
                break;
            case "paste":
                ClipData clip = getSystemService(ClipboardManager.class).getPrimaryClip();
                CharSequence text = clip == null || clip.getItemCount() == 0 ? "" : clip.getItemAt(0).coerceToText(this);
                send("type", "paste", "text", String.valueOf(text));
                break;
            case "exit":
                moveTaskToBack(true);   // keeps the current post and downloads
                break;
            case "browse":
                Uri link = Uri.parse(message.getString("url"));
                if ("https".equals(link.getScheme())) view(link, null);
                break;
            case "open":
                view(Uri.parse(message.getString("uri")), message.getString("mime"));
                break;
            case "share":
                Uri uri = Uri.parse(message.getString("uri"));
                Intent share = new Intent(Intent.ACTION_SEND).setType(message.getString("mime"))
                        .putExtra(Intent.EXTRA_STREAM, uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                share.setClipData(ClipData.newRawUri("", uri));
                startActivity(Intent.createChooser(share, null));
                break;
            default:
        }
    }

    private void askToNotify() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 1);
    }

    // -------------------------------------------------------------- copied links

    private void askToWatch() {
        if (CopyService.stay() || CopyService.on(this)) { watching(true); return; }
        try {
            startActivity(new Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS));
            askedToWatch = true;
            android.widget.Toast.makeText(this, "Tap Snipsave under downloaded or installed apps, turn it on, then come back", android.widget.Toast.LENGTH_LONG).show();
        } catch (ActivityNotFoundException none) { tellWatch("This phone doesn't let apps notice copied links."); }
    }

    private void watching(boolean allowed) {
        if (allowed) askToNotify();
        tellWatch(allowed ? "" : "Snipsave needs to be on under Accessibility. If Android calls it a restricted setting, open Snipsave's App info, "
                + "tap the three dots, choose \"Allow restricted settings\", then try again.");
    }

    private void tellWatch(String reason) {
        if (page == null) return;
        // Up to 1.5.1 this was a floating button. Whoever used it is told once about its replacement.
        android.content.SharedPreferences before = getSharedPreferences("float", MODE_PRIVATE);
        boolean on = CopyService.on(this), moved = before.getBoolean("on", false);
        if (moved) before.edit().clear().apply();
        send("type", "watch", "on", on ? "1" : "", "reason", reason, "moved", moved && !on ? "1" : "");
    }

    // ------------------------------------------------------------- new versions

    private void checkForUpdate() {
        long now = android.os.SystemClock.elapsedRealtime();
        if (updating || updateChecked != 0 && now - updateChecked < 3 * 60 * 60 * 1000L) return;
        updateChecked = now;
        new Thread(() -> {
            try {
                Updater.Release found = Updater.check();
                runOnUiThread(() -> { if (!updating) { update = found; offerUpdate(); } });
            } catch (Exception offline) {
                android.util.Log.i("Snipsave", "Could not check for an update: " + offline);
                runOnUiThread(() -> updateChecked = 0);   // try again next time the app comes up
            }
        }).start();
    }

    private void offerUpdate() {
        if (update == null || page == null || updating) return;
        UpdateJob.clearNotice(this);
        send("type", "update", "version", update.version, "notes", update.notes, "size", String.valueOf(update.size));
    }

    private void installUpdate() {
        if (update == null || updating) return;
        if (!getPackageManager().canRequestPackageInstalls()) {   // ask before downloading, not after
            updateFailed("Turn on \"Allow from this source\" for Snipsave, then come back here.");
            try {
                startActivity(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName())));
                askedToAllow = true;
            } catch (ActivityNotFoundException none) { /* the message says what to do */ }
            return;
        }
        updating = true;
        Updater.Release release = update;
        new Thread(() -> {
            try {
                Updater.install(getApplicationContext(), release,
                        percent -> runOnUiThread(() -> send("type", "updating", "percent", String.valueOf(percent))));
            } catch (Exception failed) {
                android.util.Log.w("Snipsave", "Could not download the update", failed);
                runOnUiThread(() -> updateFailed("The update couldn't be downloaded. Check your connection and free space, then try again."));
            }
        }).start();
    }

    private void installed(Intent result) {
        int status = result.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            confirmInstall = result.getParcelableExtra(Intent.EXTRA_INTENT);
            if (visible) askToInstall();
        } else if (status == PackageInstaller.STATUS_FAILURE_ABORTED) {
            updateFailed("");   // the person said no; keep offering quietly
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            android.util.Log.w("Snipsave", "Update refused: " + result.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
            updateFailed(status == PackageInstaller.STATUS_FAILURE_STORAGE
                    ? "Your phone needs more free space for this update." : "Android couldn't install the update.");
        }
    }

    private void askToInstall() {
        Intent confirm = confirmInstall;
        confirmInstall = null;
        send("type", "updating", "percent", "100");
        try { startActivity(confirm); }
        catch (RuntimeException none) { updateFailed("Android couldn't install the update."); }
    }

    private void updateFailed(String reason) {
        updating = false;
        send("type", "updateFailed", "reason", reason);
    }

    private void saved(String id, Gallery.Saved file) {
        if (file == null) send("type", "saved", "id", id);
        else send("type", "saved", "id", id, "uri", file.uri, "mime", file.mime, "place", file.place,
                "name", file.name, "size", String.valueOf(file.size));
    }

    private void send(String... pairs) {
        if (page == null) return;
        JSONObject message = new JSONObject();
        try { for (int i = 0; i < pairs.length; i += 2) message.put(pairs[i], pairs[i + 1]); }
        catch (JSONException impossible) { return; }
        page.postMessage(message.toString());
    }

    private void view(Uri uri, String mime) {
        Intent intent = new Intent(Intent.ACTION_VIEW).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        if (mime == null) intent.setData(uri); else intent.setDataAndType(uri, mime);
        try { startActivity(intent); }
        catch (ActivityNotFoundException none) {
            android.widget.Toast.makeText(this, "No app can open this file.", android.widget.Toast.LENGTH_SHORT).show();
        }
    }

    // ------------------------------------------------------------ full-screen video

    private void leaveFullscreen() {
        if (fullscreen == null) return;
        root.removeView(fullscreen);
        fullscreen = null;
        fullscreenDone.onCustomViewHidden();
        bars(true);
    }

    private void bars(boolean visible) {
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller == null) return;
            if (visible) controller.show(WindowInsets.Type.systemBars()); else controller.hide(WindowInsets.Type.systemBars());
        } else {
            if (visible) setBarIcons();
            else getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
        }
    }

    @Override public void onBackPressed() {
        if (fullscreen != null) leaveFullscreen();
        else if (page != null) send("type", "back");   // the page goes back, or answers "exit"
        else moveTaskToBack(true);
    }
}
