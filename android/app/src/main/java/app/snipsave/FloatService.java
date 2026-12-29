package app.snipsave;

import android.annotation.SuppressLint;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ServiceInfo;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.util.Base64;
import android.util.Log;
import android.view.ContextThemeWrapper;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.util.Set;

/**
 * The floating button and the card it opens. Android only lets an app read the clipboard while one of its
 * windows has the focus, so a tap on the button opens the card, and the card reads the link.
 */
public class FloatService extends Service {
    private static final String CHANNEL = "float", OFF = "app.snipsave.FLOAT_OFF";
    private static final int NOTICE = 3;
    private static FloatService running;
    private static boolean appInFront;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final DownloadService.Listener saves = this::saved;
    private Context themed;
    private WindowManager windows;
    private ImageView button;
    private TextView bin;
    private WindowManager.LayoutParams buttonAt, cardAt;
    private FrameLayout card;
    private TextView waiting;
    private WebView web;
    private JavaScriptReplyProxy page;
    private String link;                 // read from the clipboard, not yet shown
    private boolean cardShown, reading, starting, ending, waited;

    // ------------------------------------------------------------------ on and off

    private static SharedPreferences choices(Context context) { return context.getSharedPreferences("float", MODE_PRIVATE); }

    static boolean on(Context context) { return choices(context).getBoolean("on", false) && Settings.canDrawOverlays(context); }

    static void turn(Context context, boolean on) {
        choices(context).edit().putBoolean("on", on).apply();
        if (on) start(context); else if (running != null) running.turnOff();
    }

    static void start(Context context) {
        if (!on(context)) return;
        if (running != null) { running.stay(); return; }
        try { context.startForegroundService(new Intent(context, FloatService.class)); }
        catch (RuntimeException refused) { Log.w("Snipsave", "The button couldn't start", refused); }
    }

    /** The button would only be in the way inside Snipsave itself. */
    static void appInFront(boolean front) {
        appInFront = front;
        if (running != null) running.arrange();
    }

    @Override public void onCreate() {
        themed = new ContextThemeWrapper(this, R.style.App);
        windows = getSystemService(WindowManager.class);
        NotificationChannel channel = new NotificationChannel(CHANNEL, "Floating button", NotificationManager.IMPORTANCE_LOW);
        channel.setShowBadge(false);
        getSystemService(NotificationManager.class).createNotificationChannel(channel);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent off = PendingIntent.getService(this, 1, new Intent(this, FloatService.class).setAction(OFF), PendingIntent.FLAG_IMMUTABLE);
        Notification notice = new Notification.Builder(this, CHANNEL).setSmallIcon(R.drawable.ic_download)
                .setContentTitle("Floating button is on").setContentText("Copy a link, then tap the button to save it")
                .setContentIntent(open).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "Turn off", off).build()).build();
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTICE, notice, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(NOTICE, notice, 0);
        if (intent != null && OFF.equals(intent.getAction())) { turnOff(); return START_NOT_STICKY; }
        if (!on(this)) { stopSelf(); return START_NOT_STICKY; }
        if (button == null) {
            try { addButton(); }
            catch (RuntimeException refused) { Log.w("Snipsave", "No floating button", refused); button = null; stopSelf(); return START_NOT_STICKY; }
            running = this;
            DownloadService.listeners.add(saves);
        }
        return START_STICKY;
    }

    private void turnOff() {
        choices(this).edit().putBoolean("on", false).apply();
        ending = true;
        arrange();
        main.removeCallbacks(end);
        main.post(end);
    }

    private void stay() {
        ending = false;
        main.removeCallbacks(end);
        arrange();
    }

    /** Waits for running downloads, so the page can still put them in the library. */
    private final Runnable end = new Runnable() {
        @Override public void run() {
            if (cardShown || DownloadService.busy()) { waited = true; main.postDelayed(this, 2000); }
            else if (waited) { waited = false; main.postDelayed(this, 2000); }
            else stopSelf();
        }
    };

    @Override public void onDestroy() {
        running = null;
        main.removeCallbacksAndMessages(null);
        DownloadService.listeners.remove(saves);
        closePage();
        for (View view : new View[]{button, bin, card}) if (view != null && view.isAttachedToWindow()) windows.removeViewImmediate(view);
    }

    @Override public IBinder onBind(Intent intent) { return null; }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        if (button == null) return;
        settle(false);
        arrange();
        if (card != null) { paintCard(); sizeCard(cardAt.height); }
    }

    // ------------------------------------------------------------------ the button

    private int px(float dp) { return Math.round(dp * getResources().getDisplayMetrics().density); }

    private static WindowManager.LayoutParams floating(int width, int height, int flags) {
        return new WindowManager.LayoutParams(width, height, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED | flags, PixelFormat.TRANSLUCENT);
    }

    /** The part of the screen that isn't under the system's bars. */
    private Rect room() {
        android.util.DisplayMetrics size = getResources().getDisplayMetrics();
        return new Rect(0, 0, size.widthPixels, size.heightPixels);
    }

    private void addButton() {
        button = new ImageView(themed);
        button.setImageResource(R.drawable.float_button);
        button.setContentDescription("Save the copied link with Snipsave");
        button.setAlpha(.9f);
        buttonAt = floating(px(54), px(54), WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE);
        buttonAt.gravity = Gravity.TOP | Gravity.LEFT;
        buttonAt.setTitle("Snipsave button");
        settle(false);
        button.setOnClickListener(view -> openCard());
        button.setOnTouchListener(new Drag());
        windows.addView(button, buttonAt);
        arrange();
    }

    /** Rests at the side of the screen, where it was last left. */
    private void settle(boolean remember) {
        Rect room = room();
        SharedPreferences kept = choices(this);
        if (remember) kept.edit().putBoolean("left", buttonAt.x + buttonAt.width / 2 < room.width() / 2)
                .putFloat("down", (float) buttonAt.y / Math.max(1, room.height())).apply();
        buttonAt.x = kept.getBoolean("left", false) ? px(6) : room.width() - buttonAt.width - px(6);
        buttonAt.y = Math.max(px(8), Math.min(Math.round(kept.getFloat("down", .72f) * room.height()), room.height() - buttonAt.height - px(8)));
        if (button.isAttachedToWindow()) windows.updateViewLayout(button, buttonAt);
    }

    /** Out of the way inside Snipsave, under its own card, and during sideways video. */
    private void arrange() {
        boolean sideways = getResources().getConfiguration().orientation == Configuration.ORIENTATION_LANDSCAPE;
        if (button != null) button.setVisibility(ending || appInFront || cardShown || sideways ? View.GONE : View.VISIBLE);
    }

    private final class Drag implements View.OnTouchListener {
        private float fromX, fromY;
        private int startX, startY;
        private boolean moving;

        @Override public boolean onTouch(View view, MotionEvent event) {
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    fromX = event.getRawX(); fromY = event.getRawY(); startX = buttonAt.x; startY = buttonAt.y; moving = false;
                    view.setAlpha(1);
                    return true;
                case MotionEvent.ACTION_MOVE:
                    float dx = event.getRawX() - fromX, dy = event.getRawY() - fromY;
                    if (!moving && Math.hypot(dx, dy) < ViewConfiguration.get(FloatService.this).getScaledTouchSlop()) return true;
                    if (!moving) { moving = true; showBin(true); }
                    buttonAt.x = startX + Math.round(dx); buttonAt.y = startY + Math.round(dy);
                    windows.updateViewLayout(button, buttonAt);
                    bin.setScaleX(overBin() ? 1.15f : 1); bin.setScaleY(overBin() ? 1.15f : 1);
                    return true;
                default:
                    view.setAlpha(.9f);
                    if (!moving) { if (event.getActionMasked() == MotionEvent.ACTION_UP) view.performClick(); return true; }
                    boolean drop = event.getActionMasked() == MotionEvent.ACTION_UP && overBin();
                    showBin(false);
                    if (drop) turnOff(); else settle(true);
                    return true;
            }
        }

        private boolean overBin() {
            int[] a = new int[2], b = new int[2];
            button.getLocationOnScreen(a); bin.getLocationOnScreen(b);
            return Math.hypot(a[0] + button.getWidth() / 2f - b[0] - bin.getWidth() / 2f, a[1] + button.getHeight() / 2f - b[1] - bin.getHeight() / 2f) < px(70);
        }
    }

    private void showBin(boolean show) {
        if (bin == null) {
            bin = new TextView(themed);
            bin.setText("Turn off");
            bin.setTextColor(Color.WHITE);
            bin.setTextSize(15);
            bin.setGravity(Gravity.CENTER);
            bin.setBackground(rounded(0xE617161A, 24));
            WindowManager.LayoutParams at = floating(px(132), px(48),
                    WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE | WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE);
            at.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            at.y = px(40);
            windows.addView(bin, at);
        }
        bin.setVisibility(show ? View.VISIBLE : View.GONE);
    }

    private GradientDrawable rounded(int color, float radius) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(color);
        shape.setCornerRadius(px(radius));
        return shape;
    }

    // -------------------------------------------------------------------- the card

    private void openCard() {
        if (cardShown) return;
        main.removeCallbacks(idle);
        cardShown = true;
        reading = true;
        link = null;
        if (card == null) {
            card = new FrameLayout(themed) {
                @Override public void onWindowFocusChanged(boolean focused) {
                    super.onWindowFocusChanged(focused);
                    if (focused && reading) readClipboard(0);
                }
            };
            waiting = new TextView(themed);
            waiting.setText("Getting ready");
            waiting.setTextSize(16);
            waiting.setGravity(Gravity.CENTER);
            card.addView(waiting, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
            // Touches beside the card still reach the app behind it.
            cardAt = floating(0, px(96), WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL | WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM);
            cardAt.gravity = Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL;
            cardAt.y = px(10);
            cardAt.windowAnimations = android.R.style.Animation_InputMethod;
            cardAt.setTitle("Snipsave card");
        }
        paintCard();
        focusable(true);
        sizeCard(px(96));
        if (web != null) web.setVisibility(View.INVISIBLE);
        waiting.setVisibility(View.VISIBLE);
        windows.addView(card, cardAt);
        arrange();
        // Without the focus there is no reading the link; say so rather than wait for ever.
        main.postDelayed(() -> { if (reading) { reading = false; got(""); } }, 2500);
        if (web == null || !Engine.running()) openPage();
    }

    private void paintCard() {
        themed = new ContextThemeWrapper(createConfigurationContext(getResources().getConfiguration()), R.style.App);
        card.setBackground(rounded(themed.getColor(R.color.background), 26));
        waiting.setTextColor(themed.getColor(R.color.ink));
    }

    private void focusable(boolean on) {
        if (on) cardAt.flags &= ~WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
        else cardAt.flags |= WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE;
    }

    private void sizeCard(int height) {
        cardAt.width = Math.min(room().width() - px(20), px(440));
        cardAt.height = Math.min(height, room().height() - px(80));
        if (card.isAttachedToWindow()) windows.updateViewLayout(card, cardAt);
    }

    /** The focus can arrive a moment before Android starts allowing the read. */
    private void readClipboard(int tries) {
        if (!reading) return;
        ClipData clip = null;
        try { clip = getSystemService(ClipboardManager.class).getPrimaryClip(); }
        catch (RuntimeException refused) { Log.i("Snipsave", "Clipboard refused: " + refused); }
        if (clip == null && tries < 6) { main.postDelayed(() -> readClipboard(tries + 1), 80); return; }
        reading = false;
        got(clip == null || clip.getItemCount() == 0 ? "" : String.valueOf(clip.getItemAt(0).coerceToText(this)));
    }

    private void got(String text) {
        link = text;
        // Give the keyboard and the Back button back to the app behind.
        focusable(false);
        if (card.isAttachedToWindow()) windows.updateViewLayout(card, cardAt);
        deliver();
    }

    private void deliver() {
        if (link == null || page == null || !cardShown) return;
        send("type", "link", "text", link);
        link = null;
    }

    private void hideCard() {
        if (!cardShown) return;
        cardShown = false;
        reading = false;
        if (card.isAttachedToWindow()) windows.removeView(card);
        arrange();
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
        waiting.setText("Getting ready");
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
                if (link == null && !reading) { web.setVisibility(View.VISIBLE); waiting.setVisibility(View.INVISIBLE); }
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
