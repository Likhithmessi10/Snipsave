package app.snipsave;

import android.accessibilityservice.AccessibilityService;
import android.annotation.SuppressLint;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.util.Base64;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.ContextThemeWrapper;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.textclassifier.TextClassifier;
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
import java.util.regex.Pattern;

/**
 * Shows the card after a YouTube, Instagram or X link is copied. Android tells no app about a copy in another one, so
 * this accessibility service looks for the signs of it (a tap on "Copy link", Android's own "copied" notice), and only
 * then looks at the clipboard. It can't see what is on the screen: see res/xml/copied_links.xml.
 */
public class CopyService extends AccessibilityService {
    /** Links worth a card, the same as on Windows. */
    private static final Pattern SAVEABLE = Pattern.compile("^https?://(?:(?:www\\.|m\\.|music\\.)?youtube\\.com/(?:watch\\?|shorts/|live/)|youtu\\.be/[\\w-]|(?:www\\.)?instagram\\.com/(?:[\\w.]+/)?(?:p|reels?|tv|share)/[\\w-]|(?:www\\.|mobile\\.)?(?:x|twitter)\\.com/\\w+/status/\\d)\\S*$", Pattern.CASE_INSENSITIVE);
    private static final Pattern SITE = Pattern.compile("youtu\\.?be|instagram\\.com|x\\.com/|twitter\\.com", Pattern.CASE_INSENSITIVE);
    /** "Copy", or how it starts, in the languages Snipsave is likely to meet. Newer phones don't need it. */
    private static final Pattern COPY = Pattern.compile("cop(y|i)|kop(ier|i|y)|\u0915\u0949\u092a\u0940|\u0c15\u0c3e\u0c2a\u0c40|"
            + "\u0ba8\u0b95\u0bb2|\u0995\u09aa\u09bf|\u043a\u043e\u043f\u0438\u0440|\u590d\u5236|\u8907\u88fd|\u30b3\u30d4\u30fc|\ubcf5\uc0ac|\u0646\u0633\u062e",
            Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE);
    private static CopyService running;
    private static boolean appInFront;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final DownloadService.Listener saves = this::saved;
    private Context themed;
    private WindowManager windows;
    private WindowManager.LayoutParams cardAt;
    private View peek;                   // the unseen window that lets the clipboard be read
    private long peekEnds, lastCopy;
    private FrameLayout card;
    private TextView waiting;
    private WebView web;
    private JavaScriptReplyProxy page;
    private String link;                 // copied, not yet shown
    private boolean cardShown, starting, ending, waited;

    // ------------------------------------------------------------------ on and off

    /** Android keeps this choice, and starts the service with the phone. */
    static boolean on(Context context) {
        if (running != null) return !running.ending;
        String all = Settings.Secure.getString(context.getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if (all == null) return false;
        ComponentName mine = new ComponentName(context, CopyService.class);
        for (String one : all.split(":")) if (mine.equals(ComponentName.unflattenFromString(one))) return true;
        return false;
    }

    static void turnOff() {
        if (running == null) return;
        running.ending = true;
        running.main.post(running.end);
    }

    /** True if it was still on its way out, so there is nothing to ask Android. */
    static boolean stay() {
        if (running == null) return false;
        running.ending = false;
        running.main.removeCallbacks(running.end);
        return true;
    }

    /** Inside Snipsave there is no need for a card; what it was saving carries on and joins the library. */
    static void appInFront(boolean front) {
        appInFront = front;
        if (front && running != null) running.hideCard();
    }

    /** Waits for running downloads, so the page can still put them in the library. */
    private final Runnable end = new Runnable() {
        @Override public void run() {
            if (cardShown || DownloadService.busy()) { waited = true; main.postDelayed(this, 2000); }
            else if (waited) { waited = false; main.postDelayed(this, 2000); }
            else disableSelf();
        }
    };

    @Override protected void onServiceConnected() {
        if (running == this) return;
        themed = new ContextThemeWrapper(this, R.style.App);
        windows = getSystemService(WindowManager.class);
        running = this;
        lastCopy = System.currentTimeMillis();
        DownloadService.listeners.add(saves);
    }

    @Override public void onDestroy() {
        if (running == this) running = null;
        main.removeCallbacksAndMessages(null);
        DownloadService.listeners.remove(saves);
        closePage();
        for (View view : new View[]{peek, card}) if (view != null && view.isAttachedToWindow()) windows.removeViewImmediate(view);
    }

    @Override public void onInterrupt() { /* nothing is spoken */ }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        if (card != null) { paintCard(); sizeCard(cardAt.height); }
    }

    // ------------------------------------------------------------ noticing a copy

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        if (appInFront || ending || peek != null || windows == null) return;
        String from = String.valueOf(event.getPackageName());
        boolean system = from.equals("com.android.systemui");
        switch (event.getEventType()) {
            case AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED:
            case AccessibilityEvent.TYPE_ANNOUNCEMENT:
                // Android 13 and newer show a preview of what was copied, and say so when it changes.
                if (!system || !SITE.matcher(String.valueOf(event.getText())).find() && !saysCopy(event)) return;
                break;
            case AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED:   // short messages such as "Link copied"
                if (!String.valueOf(event.getClassName()).startsWith("android.widget.Toast") || !saysCopy(event)) return;
                break;
            case AccessibilityEvent.TYPE_VIEW_CLICKED:
                if (system || !saysCopy(event)) return;
                break;
            default: return;
        }
        peek();
    }

    private static boolean saysCopy(AccessibilityEvent event) {
        CharSequence about = event.getContentDescription();
        if (about != null && about.length() < 80 && COPY.matcher(about).find()) return true;
        for (CharSequence text : event.getText()) if (text != null && text.length() < 80 && COPY.matcher(text).find()) return true;
        return false;
    }

    /** Only a window with the focus may read the clipboard, so an unseen one takes it for a moment. */
    private void peek() {
        peekEnds = System.currentTimeMillis() + 1500;
        View view = new View(this) {
            @Override public void onWindowFocusChanged(boolean focused) {
                super.onWindowFocusChanged(focused);
                if (focused) main.post(look);
            }
        };
        WindowManager.LayoutParams at = floating(1, 1, WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE
                | WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL | WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM);
        at.gravity = Gravity.TOP | Gravity.LEFT;
        at.setTitle("Snipsave copied link");
        try { windows.addView(view, at); }
        catch (RuntimeException refused) { Log.w("Snipsave", "Could not look for the link", refused); return; }
        peek = view;
        main.postDelayed(this::endPeek, 1600);
    }

    private void endPeek() {
        main.removeCallbacks(look);
        if (peek == null) return;
        windows.removeViewImmediate(peek);
        peek = null;
    }

    private final Runnable look = new Runnable() {
        @Override public void run() {
            if (peek == null) return;
            ClipboardManager clipboard = getSystemService(ClipboardManager.class);
            ClipDescription about = null;
            try { about = clipboard.getPrimaryClipDescription(); }
            catch (RuntimeException refused) { Log.i("Snipsave", "Clipboard refused: " + refused); }
            // The sign can come a moment before the copy itself, or have been about something else.
            long now = System.currentTimeMillis(), copied = about == null ? 0 : about.getTimestamp();
            if (copied <= lastCopy || now - copied > 10000) {
                if (now < peekEnds) main.postDelayed(this, 80); else endPeek();
                return;
            }
            // Android has already judged the text: what can't be a link, or is a password, is never read.
            if (Build.VERSION.SDK_INT >= 31 && about.getClassificationStatus() == ClipDescription.CLASSIFICATION_NOT_COMPLETE && now < peekEnds) {
                main.postDelayed(this, 80);
                return;
            }
            lastCopy = copied;
            String text = maybeLink(about) ? read(clipboard) : "";
            endPeek();
            if (text.length() <= 2000 && SAVEABLE.matcher(text).find()) openCard(text);
        }
    };

    private static boolean maybeLink(ClipDescription about) {
        if (about.getExtras() != null && about.getExtras().getBoolean("android.content.extra.IS_SENSITIVE")) return false;
        return Build.VERSION.SDK_INT < 31 || about.getClassificationStatus() != ClipDescription.CLASSIFICATION_COMPLETE
                || about.getConfidenceScore(TextClassifier.TYPE_URL) > 0;
    }

    private String read(ClipboardManager clipboard) {
        try {
            ClipData clip = clipboard.getPrimaryClip();
            CharSequence text = clip == null || clip.getItemCount() == 0 ? null : clip.getItemAt(0).getText();
            if (text == null && clip != null && clip.getItemCount() > 0 && clip.getItemAt(0).getUri() != null) text = clip.getItemAt(0).getUri().toString();
            return text == null ? "" : text.toString().trim();
        } catch (RuntimeException refused) { return ""; }
    }

    // -------------------------------------------------------------------- the card

    private int px(float dp) { return Math.round(dp * getResources().getDisplayMetrics().density); }

    private static WindowManager.LayoutParams floating(int width, int height, int flags) {
        return new WindowManager.LayoutParams(width, height, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED | flags, PixelFormat.TRANSLUCENT);
    }

    private void openCard(String copied) {
        main.removeCallbacks(idle);
        link = copied;
        if (cardShown) { deliver(); return; }
        cardShown = true;
        if (card == null) {
            card = new FrameLayout(themed);
            waiting = new TextView(themed);
            waiting.setText("Link copied");
            waiting.setTextSize(16);
            waiting.setGravity(Gravity.CENTER);
            card.addView(waiting, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
            // Touches beside the card, the keyboard and the Back button still belong to the app behind it.
            cardAt = floating(0, px(96), WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL | WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE);
            cardAt.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            cardAt.y = px(10);
            cardAt.windowAnimations = android.R.style.Animation_InputMethod;
            cardAt.setTitle("Snipsave card");
        }
        paintCard();
        sizeCard(px(96));
        if (web != null) web.setVisibility(View.INVISIBLE);
        waiting.setVisibility(View.VISIBLE);
        windows.addView(card, cardAt);
        if (web == null || !Engine.running()) openPage(); else deliver();
    }

    private void paintCard() {
        themed = new ContextThemeWrapper(createConfigurationContext(getResources().getConfiguration()), R.style.App);
        card.setBackground(rounded(themed.getColor(R.color.background), 26));
        waiting.setTextColor(themed.getColor(R.color.ink));
    }

    private void sizeCard(int height) {
        DisplayMetrics room = getResources().getDisplayMetrics();
        cardAt.width = Math.min(room.widthPixels - px(20), px(440));
        cardAt.height = Math.min(height, room.heightPixels - px(80));
        if (card.isAttachedToWindow()) windows.updateViewLayout(card, cardAt);
    }

    private void deliver() {
        if (link == null || page == null || !cardShown) return;
        JSONObject message = new JSONObject();
        try { message.put("type", "link").put("text", link).put("offer", true); }
        catch (JSONException impossible) { return; }
        link = null;
        page.postMessage(message.toString());
    }

    private void hideCard() {
        if (!cardShown) return;
        cardShown = false;
        if (card.isAttachedToWindow()) windows.removeView(card);
        main.removeCallbacks(idle);
        main.postDelayed(idle, 3 * 60 * 1000L);
    }

    /** The page costs memory, so it goes once it has been unused for a while. */
    private final Runnable idle = new Runnable() {
        @Override public void run() {
            if (cardShown) return;
            if (DownloadService.busy()) main.postDelayed(this, 60 * 1000L); else closePage();
        }
    };

    private GradientDrawable rounded(int color, float radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(px(radius));
        return shape;
    }

    // ----------------------------------------------------------- the page in the card

    private void closePage() {
        page = null;
        if (web == null) return;
        if (card != null) card.removeView(web);
        web.destroy();
        web = null;
    }

    private void openPage() {
        if (starting) return;
        starting = true;
        closePage();
        new Thread(() -> {
            String address = null;
            try { address = Engine.start(this); }
            catch (Throwable failed) { Log.e("Snipsave", "Engine failed to start", failed); }
            String at = address;
            main.post(() -> {
                starting = false;
                if (running == null) return;
                if (at == null || !WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
                    waiting.setText("Snipsave couldn't start. Open the app to see why.");
                    main.postDelayed(this::hideCard, 4000);
                } else showPage(at);
            });
        }).start();
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void showPage(String address) {
        waiting.setText("Link copied");
        web = new WebView(themed);
        web.setVisibility(View.INVISIBLE);
        web.setBackgroundColor(Color.TRANSPARENT);
        web.setVerticalScrollBarEnabled(false);
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setAllowFileAccess(false);
        CookieManager.getInstance().setCookie(address, "app=" + Engine.TOKEN + "; Path=/; HttpOnly; SameSite=Strict");
        WebView mine = web;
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
                if (view == web) { hideCard(); closePage(); }
                return true;
            }
        });
        card.addView(mine, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        web.loadUrl(address + "/quick.html");
    }

    private void handle(JSONObject message) throws JSONException {
        switch (message.getString("action")) {
            case "ready": deliver(); break;
            case "size":
                sizeCard(px(message.getInt("height")));
                if (link == null) { web.setVisibility(View.VISIBLE); waiting.setVisibility(View.INVISIBLE); }
                break;
            case "hide": hideCard(); break;
            case "track": DownloadService.track(this, message.getString("id")); break;
            case "image":
                byte[] data = Base64.decode(message.getString("data"), Base64.DEFAULT);
                String id = message.getString("id"), name = message.getString("name");
                new Thread(() -> {
                    Gallery.Saved file = null;
                    try { file = Gallery.save(this, name, new ByteArrayInputStream(data)); }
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
                go(new Intent(this, MainActivity.class).setAction(Intent.ACTION_SEND).putExtra(Intent.EXTRA_TEXT, message.getString("url")));
                break;
            default:
        }
    }

    private void go(Intent intent) {
        try { startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); }
        catch (RuntimeException none) { android.widget.Toast.makeText(this, "No app can open this file.", android.widget.Toast.LENGTH_SHORT).show(); }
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
