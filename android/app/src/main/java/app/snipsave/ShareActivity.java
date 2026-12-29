package app.snipsave;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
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

/**
 * Share, then Snipsave: a small card over the app the link came from. It saves by the person's rule for the site, or
 * asks. The page inside outlives the card, so a download can finish and join the library after the card is closed.
 */
public class ShareActivity extends Activity {
    private FrameLayout root, card;
    private TextView waiting;
    private boolean closing;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        root = new FrameLayout(this);
        root.setOnClickListener(view -> close());
        root.setContentDescription("Close");
        card = new FrameLayout(this);
        card.setClickable(true);   // a touch on the card isn't one beside it
        waiting = new TextView(this);
        waiting.setText("Getting ready");
        waiting.setTextSize(16);
        waiting.setGravity(Gravity.CENTER);
        card.addView(waiting, match());
        root.addView(card, new FrameLayout.LayoutParams(0, px(96), Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL));
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(), insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        root.setSystemUiVisibility(View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
        setContentView(root);
        paint();
        size(px(96));
        String text = getIntent().getStringExtra(Intent.EXTRA_TEXT);
        Page.show(this, state == null ? text == null ? "" : text : null);
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        paint();
        size(card.getLayoutParams().height);
    }

    @Override protected void onDestroy() {
        Page.leave(this);
        super.onDestroy();
    }

    @Override public void onBackPressed() { close(); }

    /** The same as the card's own X: what is already downloading carries on. */
    private void close() { if (!Page.close(this)) finish(); }

    private int px(float dp) { return Math.round(dp * getResources().getDisplayMetrics().density); }

    private static FrameLayout.LayoutParams match() {
        return new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
    }

    private void paint() {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(getColor(R.color.background));
        shape.setCornerRadius(px(26));
        card.setBackground(shape);
        waiting.setTextColor(getColor(R.color.ink));
    }

    private void size(int height) {
        android.util.DisplayMetrics room = getResources().getDisplayMetrics();
        FrameLayout.LayoutParams at = (FrameLayout.LayoutParams) card.getLayoutParams();
        at.width = Math.min(room.widthPixels - px(20), px(440));
        at.height = Math.min(height, room.heightPixels - px(80));
        at.bottomMargin = px(10);
        card.setLayoutParams(at);
    }

    /** The page in the card. There is one at a time, and it stays until its downloads are in the library. */
    private static final class Page {
        private static Page current;

        private final Handler main = new Handler(Looper.getMainLooper());
        private final DownloadService.Listener saves = this::saved;
        private final Context app;
        private ShareActivity on;            // the card on the screen, if any
        private WebView web;
        private JavaScriptReplyProxy page;
        private String link;                 // shared, not yet handed to the page
        private boolean starting;

        private Page(Context app) {
            this.app = app;
            DownloadService.listeners.add(saves);
        }

        static void show(ShareActivity activity, String link) {
            if (current == null) current = new Page(activity.getApplicationContext());
            current.attach(activity, link);
        }

        static void leave(ShareActivity activity) { if (current != null && current.on == activity) current.detach(); }

        static boolean close(ShareActivity activity) {
            if (current == null || current.on != activity || current.page == null || current.link != null) return false;
            current.web.evaluateJavascript("document.getElementById('close').click()", null);
            return true;
        }

        private void attach(ShareActivity activity, String text) {
            main.removeCallbacks(idle);
            ShareActivity before = on;
            if (before != null && before != activity) { detach(); before.finish(); }
            main.removeCallbacks(idle);
            on = activity;
            if (text != null) link = text;
            if (web == null || !Engine.running()) { open(); return; }
            web.setVisibility(link == null ? View.VISIBLE : View.INVISIBLE);
            on.card.addView(web, match());
            deliver();
        }

        private void detach() {
            if (web != null && web.getParent() != null) ((ViewGroup) web.getParent()).removeView(web);
            on = null;
            main.removeCallbacks(idle);
            main.postDelayed(idle, 5000);
        }

        /** Goes once nothing is left to save; the pause lets the page note the last file. */
        private final Runnable idle = new Runnable() {
            @Override public void run() {
                if (on != null) return;
                if (DownloadService.busy()) { main.postDelayed(this, 5000); return; }
                DownloadService.listeners.remove(saves);
                drop();
                if (current == Page.this) current = null;
            }
        };

        private void drop() {
            page = null;
            if (web == null) return;
            if (web.getParent() != null) ((ViewGroup) web.getParent()).removeView(web);
            web.destroy();
            web = null;
        }

        private void open() {
            if (starting) return;
            starting = true;
            drop();
            new Thread(() -> {
                String address = null;
                try { address = Engine.start(app); }
                catch (Throwable failed) { Log.e("Snipsave", "Engine failed to start", failed); }
                String at = address;
                main.post(() -> {
                    starting = false;
                    if (on == null) return;
                    if (at == null || !WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER))
                        on.waiting.setText("Snipsave couldn't start. Open the app to see why.");
                    else load(at);
                });
            }).start();
        }

        @SuppressLint("SetJavaScriptEnabled")
        private void load(String address) {
            web = new WebView(new android.content.MutableContextWrapper(new android.view.ContextThemeWrapper(app, R.style.App)));
            web.setVisibility(View.INVISIBLE);
            web.setBackgroundColor(Color.TRANSPARENT);
            web.setVerticalScrollBarEnabled(false);
            web.getSettings().setJavaScriptEnabled(true);
            web.getSettings().setDomStorageEnabled(true);
            web.getSettings().setAllowFileAccess(false);
            CookieManager.getInstance().setCookie(address, "app=" + Engine.TOKEN + "; Path=/; HttpOnly; SameSite=Strict");
            WebViewCompat.addWebMessageListener(web, "SnipsaveNative", Set.of(address), (view, message, origin, isMain, reply) -> {
                if (!isMain || view != web) return;
                page = reply;
                try { handle(new JSONObject(message.getData())); } catch (JSONException ignored) { /* not ours */ }
            });
            web.setWebViewClient(new WebViewClient() {
                @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                    return !request.getUrl().toString().startsWith(address + "/");
                }
                @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                    if (view == web) { drop(); if (on != null) on.finish(); }
                    return true;
                }
            });
            on.card.addView(web, match());
            web.loadUrl(address + "/quick.html");
        }

        private void deliver() {
            if (link == null || page == null) return;
            String text = link;
            link = null;
            send("type", "link", "text", text);
        }

        private void handle(JSONObject message) throws JSONException {
            switch (message.getString("action")) {
                case "ready": deliver(); break;
                case "size":
                    if (on == null || link != null) break;
                    on.size(on.px(message.getInt("height")));
                    web.setVisibility(View.VISIBLE);
                    break;
                case "hide": if (on != null) on.finish(); break;
                case "track": DownloadService.track(app, message.getString("id")); break;
                case "image":
                    byte[] data = Base64.decode(message.getString("data"), Base64.DEFAULT);
                    String id = message.getString("id"), name = message.getString("name");
                    new Thread(() -> {
                        Gallery.Saved file = null;
                        try { file = Gallery.save(app, name, new ByteArrayInputStream(data)); }
                        catch (Exception failed) { Log.w("Snipsave", "Could not save the image", failed); }
                        Gallery.Saved result = file;
                        main.post(() -> saved(id, result));
                    }).start();
                    break;
                case "open":
                    go(new Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(message.getString("uri")), message.getString("mime"))
                            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
                    break;
                case "more":
                    go(new Intent(app, MainActivity.class).setAction(Intent.ACTION_SEND).putExtra(Intent.EXTRA_TEXT, message.getString("url")));
                    break;
                default:
            }
        }

        private void go(Intent intent) {
            if (on == null) return;
            try { on.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); }
            catch (RuntimeException none) { android.widget.Toast.makeText(app, "No app can open this file.", android.widget.Toast.LENGTH_SHORT).show(); }
        }

        private void saved(String id, Gallery.Saved file) {
            if (file == null) send("type", "saved", "id", id);
            else send("type", "saved", "id", id, "uri", file.uri, "mime", file.mime, "place", file.place, "name", file.name, "size", String.valueOf(file.size));
        }

        private void send(String... pairs) {
            if (page == null) return;
            JSONObject message = new JSONObject();
            try { for (int i = 0; i < pairs.length; i += 2) message.put(pairs[i], pairs[i + 1]); }
            catch (JSONException impossible) { return; }
            page.postMessage(message.toString());
        }
    }
}
