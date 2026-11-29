package dev.bookos.reader;

import android.app.Activity;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * bookOS's native shell: a fullscreen WebView and a tiny "server" for it.
 *
 * Everything is served from the private origin https://bookos.local, so the UI,
 * the API and the book files share one origin (the reader can reach into the
 * chapter iframe to paginate it). Nothing listens on a socket:
 * shouldInterceptRequest answers each request in-process.
 *
 *   /ui/...              the web UI, from the APK's assets
 *   /api/books           JSON list of .epub files in the Books folder
 *   /api/entries/{id}    JSON list of {name,size} inside one EPUB (for % read)
 *   /book/{id}/{path}    one file from inside the EPUB zip (no unpacking)
 *
 * Books live in the app's external files dir, so adb can push them without
 * storage permissions:  /sdcard/Android/data/dev.bookos.reader/files/Books
 */
public class MainActivity extends Activity {
    static final String HOST = "bookos.local";
    static final String ORIGIN = "https://" + HOST;

    private WebView web;
    private volatile String lastInsetsJs;
    private File booksDir;
    private final Map<String, File> bookFiles = new HashMap<>();
    private final Map<String, ZipFile> zips = new HashMap<>();

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        File ext = getExternalFilesDir(null);
        booksDir = new File(ext != null ? ext : getFilesDir(), "Books");
        //noinspection ResultOfMethodCallIgnored
        booksDir.mkdirs();

        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        WebView.setWebContentsDebuggingEnabled(true); // chrome://inspect
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#F7F6F2"));
        web.setLongClickable(false);
        web.setOnLongClickListener(v -> true);
        web.setHapticFeedbackEnabled(false);
        web.setOverScrollMode(View.OVER_SCROLL_NEVER);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);          // localStorage: progress + prefs
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setTextZoom(100);                    // our own Aa control drives size
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (!HOST.equals(u.getHost())) return null;
                try {
                    return serve(u);
                } catch (Exception e) {
                    return text(500, "text/plain", String.valueOf(e));
                }
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                // Insets usually arrive before the page's JS exists; replay them.
                if (lastInsetsJs != null) v.evaluateJavascript(lastInsetsJs, null);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                // A dedicated reader: never navigate away from our own origin.
                return !HOST.equals(r.getUrl().getHost());
            }
        });

        // Pass the display-cutout / system-bar insets to CSS. Android 15
        // (targetSdk 35) draws apps edge to edge, so the UI pads itself.
        web.setOnApplyWindowInsetsListener((v, insets) -> {
            pushInsets(insets);
            return insets;
        });

        setContentView(web);
        // Recreated (e.g. display density changed)? Ask the UI to restore its view.
        web.loadUrl(ORIGIN + "/ui/index.html" + (state != null ? "?restore=1" : ""));
    }

    // Coming back to the app (or a new adb push + am start): refresh the shelf.
    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) web.evaluateJavascript("window.bookosResume && bookosResume()", null);
    }

    @Override
    protected void onNewIntent(android.content.Intent intent) {
        super.onNewIntent(intent);
        if (web != null) web.evaluateJavascript("window.bookosResume && bookosResume()", null);
    }

    // ---------- immersive, e-reader style: no system bars ----------
    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) hideSystemBars();
    }

    private void hideSystemBars() {
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            WindowInsetsController c = getWindow().getInsetsController();
            if (c != null) {
                c.hide(WindowInsets.Type.systemBars());
                c.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            }
        } else {
            getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
        }
    }

    private void pushInsets(WindowInsets in) {
        int t = 0, b = 0, l = 0, r = 0;
        if (Build.VERSION.SDK_INT >= 30) {
            Insets i = in.getInsets(WindowInsets.Type.displayCutout() | WindowInsets.Type.systemBars());
            t = i.top; b = i.bottom; l = i.left; r = i.right;
        } else if (Build.VERSION.SDK_INT >= 28 && in.getDisplayCutout() != null) {
            t = in.getDisplayCutout().getSafeInsetTop(); b = in.getDisplayCutout().getSafeInsetBottom();
        }
        float d = getResources().getDisplayMetrics().density; // device px -> CSS px
        String js = String.format(Locale.US,
            "window.bookosInsets && bookosInsets(%.1f,%.1f,%.1f,%.1f)", t / d, r / d, b / d, l / d);
        lastInsetsJs = js;
        web.post(() -> web.evaluateJavascript(js, null));
    }

    // ---------- back button: let the UI step back (reader -> library -> home) ----------
    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        web.evaluateJavascript("window.bookosBack ? bookosBack() : false", handled -> {
            if (!"true".equals(handled) && !isTaskRoot()) super.onBackPressed();
        });
    }

    @Override
    protected void onDestroy() {
        synchronized (zips) {
            for (ZipFile z : zips.values()) try { z.close(); } catch (IOException ignored) { }
            zips.clear();
        }
        web.destroy();
        super.onDestroy();
    }

    // ---------- the in-process "server" ----------
    private WebResourceResponse serve(Uri u) throws Exception {
        String path = u.getPath() == null ? "/" : u.getPath(); // already %-decoded
        if (path.startsWith("/ui/")) {
            String asset = "ui/" + path.substring(4);
            if (asset.contains("..")) return text(404, "text/plain", "not found");
            try {
                return stream(mimeOf(asset), getAssets().open(asset), false);
            } catch (IOException e) {
                return text(404, "text/plain", "not found");
            }
        }
        if (path.equals("/api/books")) return json(listBooks().toString());
        if (path.startsWith("/api/entries/")) {
            ZipFile z = zipFor(path.substring("/api/entries/".length()));
            if (z == null) return text(404, "text/plain", "no such book");
            JSONArray a = new JSONArray();
            Enumeration<? extends ZipEntry> en = z.entries();
            while (en.hasMoreElements()) {
                ZipEntry e = en.nextElement();
                a.put(new JSONObject().put("name", e.getName()).put("size", Math.max(0, e.getSize())));
            }
            return json(a.toString());
        }
        if (path.startsWith("/book/")) {
            String rest = path.substring(6);
            int slash = rest.indexOf('/');
            if (slash < 0) return text(404, "text/plain", "bad path");
            ZipFile z = zipFor(rest.substring(0, slash));
            if (z == null) return text(404, "text/plain", "no such book");
            String name = rest.substring(slash + 1);
            ZipEntry e = z.getEntry(name);
            if (e == null) return text(404, "text/plain", "not in book: " + name);
            return stream(mimeOf(name), z.getInputStream(e), true);
        }
        return text(404, "text/plain", "not found");
    }

    private JSONArray listBooks() throws JSONException {
        JSONArray a = new JSONArray();
        File[] files = booksDir.listFiles((dir, n) -> n.toLowerCase(Locale.ROOT).endsWith(".epub"));
        if (files == null) return a;
        Arrays.sort(files, (x, y) -> x.getName().compareToIgnoreCase(y.getName()));
        synchronized (bookFiles) {
            for (File f : files) {
                String id = idOf(f.getName());
                bookFiles.put(id, f);
                a.put(new JSONObject().put("id", id).put("file", f.getName())
                    .put("size", f.length()).put("mtime", f.lastModified()));
            }
        }
        return a;
    }

    private ZipFile zipFor(String id) throws IOException, JSONException {
        File f;
        synchronized (bookFiles) {
            if (!bookFiles.containsKey(id)) listBooks();
            f = bookFiles.get(id);
        }
        if (f == null) return null;
        synchronized (zips) {
            ZipFile z = zips.get(id);
            if (z == null) { z = new ZipFile(f); zips.put(id, z); }
            return z;
        }
    }

    private static String idOf(String name) {
        try {
            byte[] h = MessageDigest.getInstance("SHA-1").digest(name.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 6; i++) sb.append(String.format("%02x", h[i]));
            return sb.toString();
        } catch (Exception e) {
            return Integer.toHexString(name.hashCode());
        }
    }

    private static String mimeOf(String name) {
        String n = name.toLowerCase(Locale.ROOT);
        if (n.endsWith(".xhtml") || n.endsWith(".xht")) return "application/xhtml+xml";
        if (n.endsWith(".html") || n.endsWith(".htm")) return "text/html";
        if (n.endsWith(".css")) return "text/css";
        if (n.endsWith(".js")) return "text/javascript";
        if (n.endsWith(".json")) return "application/json";
        if (n.endsWith(".svg")) return "image/svg+xml";
        if (n.endsWith(".png")) return "image/png";
        if (n.endsWith(".jpg") || n.endsWith(".jpeg")) return "image/jpeg";
        if (n.endsWith(".gif")) return "image/gif";
        if (n.endsWith(".webp")) return "image/webp";
        if (n.endsWith(".ttf")) return "font/ttf";
        if (n.endsWith(".otf")) return "font/otf";
        if (n.endsWith(".woff")) return "font/woff";
        if (n.endsWith(".woff2")) return "font/woff2";
        if (n.endsWith(".opf") || n.endsWith(".ncx") || n.endsWith(".xml")) return "application/xml";
        return "application/octet-stream";
    }

    private static WebResourceResponse stream(String mime, InputStream in, boolean cacheable) {
        Map<String, String> h = new HashMap<>();
        h.put("Cache-Control", cacheable ? "max-age=3600" : "no-cache");
        boolean textual = mime.startsWith("text/") || mime.contains("xml") || mime.contains("json")
            || mime.contains("javascript");
        return new WebResourceResponse(mime, textual ? "utf-8" : null, 200, "OK", h, in);
    }

    private static WebResourceResponse json(String body) {
        return text(200, "application/json", body);
    }

    private static WebResourceResponse text(int code, String mime, String body) {
        Map<String, String> h = new HashMap<>();
        h.put("Cache-Control", "no-store");
        return new WebResourceResponse(mime, "utf-8", code, code == 200 ? "OK" : "Error", h,
            new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }
}
