package app.financas;

import android.annotation.SuppressLint;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.print.PrintAttributes;
import android.print.PrintManager;
import android.util.Log;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.activity.ComponentActivity;
import androidx.activity.EdgeToEdge;
import androidx.activity.OnBackPressedCallback;
import androidx.activity.SystemBarStyle;
import androidx.activity.result.ActivityResultLauncher;
import androidx.activity.result.contract.ActivityResultContracts;
import androidx.core.graphics.Insets;
import androidx.core.splashscreen.SplashScreen;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;

import com.chaquo.python.PyObject;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.TimeZone;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * The whole system runs on the phone: Python (Chaquopy) starts expensemanager/localserver.py,
 * which serves the same screens as the site on 127.0.0.1, and this activity shows them in a
 * WebView. Nothing is loaded from the internet; links to other sites open outside the app.
 */
public class MainActivity extends ComponentActivity {
    private static final String TAG = "Financas";

    private final ExecutorService background = Executors.newSingleThreadExecutor();
    private final Handler main = new Handler(Looper.getMainLooper());

    private FrameLayout root;
    private WebView web;
    private String origin;              // "http://127.0.0.1:<port>"
    private volatile boolean ready;     // keeps the splash on screen until the first page is shown
    private ValueCallback<Uri[]> pendingUpload;
    private String pendingDownload;
    private ConnectivityManager.NetworkCallback networkCallback;

    private final ActivityResultLauncher<Intent> pickFile = registerForActivityResult(
            new ActivityResultContracts.StartActivityForResult(), result -> {
                if (pendingUpload != null) {
                    pendingUpload.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result.getResultCode(), result.getData()));
                    pendingUpload = null;
                }
            });

    private final ActivityResultLauncher<Intent> saveFile = registerForActivityResult(
            new ActivityResultContracts.StartActivityForResult(), result -> {
                String url = pendingDownload;
                pendingDownload = null;
                Uri target = result.getData() != null ? result.getData().getData() : null;
                if (result.getResultCode() == RESULT_OK && url != null && target != null) download(url, target);
            });

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        SplashScreen splash = SplashScreen.installSplashScreen(this);
        super.onCreate(savedInstanceState);
        splash.setKeepOnScreenCondition(() -> !ready);
        // Target 35 and newer draw behind the system bars: light bars, and the content padded by the insets.
        EdgeToEdge.enable(this, SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT),
                SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT));

        root = new FrameLayout(this);
        root.setBackgroundColor(getColor(R.color.surface));
        ViewCompat.setOnApplyWindowInsetsListener(root, (view, insets) -> {
            Insets bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() | WindowInsetsCompat.Type.displayCutout()
                    | WindowInsetsCompat.Type.ime());
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return WindowInsetsCompat.CONSUMED;
        });
        setContentView(root);

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                goBack();
            }
        });
        start();
    }

    /** Python and the local server; the first time also creates the database (a few seconds). */
    private void start() {
        ready = false;
        background.execute(() -> {
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
                PyObject server = Python.getInstance().getModule("expensemanager.localserver");
                String url = server.callAttr("start", getFilesDir().getAbsolutePath(), TimeZone.getDefault().getID()).toString();
                main.post(() -> show(url));
            } catch (Throwable error) {
                Log.e(TAG, "start", error);
                main.post(this::showStartError);
            }
        });
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void show(String url) {
        Uri parsed = Uri.parse(url);
        origin = parsed.getScheme() + "://" + parsed.getHost() + ":" + parsed.getPort();
        WebView.setWebContentsDebuggingEnabled((getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0);

        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.page));
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportMultipleWindows(false);
        settings.setSupportZoom(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptCookie(true);

        web.addJavascriptInterface(new Bridge(), "AndroidApp");
        web.setWebViewClient(new Client());
        web.setWebChromeClient(new Chrome());
        web.setDownloadListener((link, userAgent, disposition, mime, length) -> askWhereToSave(link, disposition, mime));

        root.removeAllViews();
        root.addView(web, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        web.loadUrl(url);
        // Never stay on the splash forever, even if the first page is slow.
        main.postDelayed(() -> {
            if (!ready && web != null) web.clearHistory();
            ready = true;
        }, 8000);
    }

    private void showStartError() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        int pad = (int) (24 * getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad, pad, pad);
        TextView text = new TextView(this);
        text.setText(R.string.start_failed);
        text.setTextSize(18);
        text.setGravity(Gravity.CENTER);
        Button retry = new Button(this);
        retry.setText(R.string.try_again);
        retry.setOnClickListener(v -> start());
        box.addView(text);
        box.addView(retry);
        root.removeAllViews();
        root.addView(box);
        ready = true;
    }

    private boolean isOurs(Uri uri) {
        return origin != null && origin.equals(uri.getScheme() + "://" + uri.getHost() + ":" + uri.getPort());
    }

    /** Back: closes an open dialog first, then goes back in the pages, then leaves the app. */
    private void goBack() {
        if (web == null) {
            finish();
            return;
        }
        String script = "(function(){var d=document.querySelectorAll('dialog[open]');if(!d.length)return false;"
                + "d=d[d.length-1];if(d.dispatchEvent(new Event('cancel',{cancelable:true})))d.close();return true;})()";
        web.evaluateJavascript(script, handled -> {
            if ("true".equals(handled)) return;
            if (web.canGoBack()) web.goBack();
            else moveTaskToBack(true);
        });
    }

    /* ---------- files: export (CSV, backup) and import (CSV, PDF, backup) ---------- */

    private void askWhereToSave(String link, String disposition, String mime) {
        if (!isOurs(Uri.parse(link))) return;
        String type = mime == null || mime.isEmpty() ? "application/octet-stream" : mime.split(";")[0].trim();
        pendingDownload = link;
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                .addCategory(Intent.CATEGORY_OPENABLE)
                .setType(type)
                .putExtra(Intent.EXTRA_TITLE, URLUtil.guessFileName(link, disposition, type));
        try {
            saveFile.launch(intent);
        } catch (ActivityNotFoundException e) {
            pendingDownload = null;
            toast(R.string.save_failed);
        }
    }

    /** The page's session cookie goes along, so the export is the same one the page asked for. */
    private void download(String link, Uri target) {
        String cookie = CookieManager.getInstance().getCookie(link);
        background.execute(() -> {
            boolean ok = false;
            HttpURLConnection connection = null;
            try {
                connection = (HttpURLConnection) new URL(link).openConnection();
                if (cookie != null) connection.setRequestProperty("Cookie", cookie);
                connection.setConnectTimeout(15000);
                connection.setReadTimeout(120000);
                if (connection.getResponseCode() == 200) {
                    try (InputStream in = connection.getInputStream();
                         OutputStream out = getContentResolver().openOutputStream(target, "wt")) {
                        if (out != null) {
                            byte[] buffer = new byte[16384];
                            for (int n; (n = in.read(buffer)) > 0; ) out.write(buffer, 0, n);
                            ok = true;
                        }
                    }
                }
            } catch (Exception e) {
                Log.e(TAG, "download", e);
            } finally {
                if (connection != null) connection.disconnect();
            }
            boolean saved = ok;
            main.post(() -> toast(saved ? R.string.saved : R.string.save_failed));
        });
    }

    private void toast(int text) {
        Toast.makeText(this, text, Toast.LENGTH_SHORT).show();
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (isOurs(uri)) return false;
            // Another site, e-mail, phone, WhatsApp: the app for it, never inside this WebView.
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE));
            } catch (ActivityNotFoundException e) {
                toast(R.string.no_app_for_link);
            }
            return true;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (!ready) {
                // The entry address (with the launch token) must not stay in the history: Back
                // from the first screen leaves the app instead of opening it again.
                view.clearHistory();
            }
            ready = true;
        }

        @Override
        public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
            // The system ended the page's process (low memory): start the screen again instead of crashing.
            root.removeAllViews();
            view.destroy();
            web = null;
            start();
            return true;
        }
    }

    private class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (pendingUpload != null) pendingUpload.onReceiveValue(null);
            pendingUpload = callback;
            try {
                pickFile.launch(params.createIntent());
            } catch (ActivityNotFoundException e) {
                pendingUpload = null;
                return false;
            }
            return true;
        }
    }

    /** window.AndroidApp in the pages (see app/static/app/js/reports.js). */
    private class Bridge {
        @JavascriptInterface
        public void print(String title) {
            main.post(() -> {
                if (web == null) return;
                String name = title == null || title.isEmpty() ? getString(R.string.app_name) : title;
                PrintManager printer = (PrintManager) getSystemService(Context.PRINT_SERVICE);
                printer.print(name, web.createPrintDocumentAdapter(name), new PrintAttributes.Builder().build());
            });
        }
    }

    /* ---------- synchronisation with the online account ---------- */

    private void requestSync(String reason) {
        if (!Python.isStarted()) return;
        background.execute(() -> {
            try {
                Python.getInstance().getModule("expensemanager.localserver").callAttr("request_sync", reason);
            } catch (Throwable error) {
                Log.w(TAG, "sync", error);
            }
        });
    }

    @Override
    protected void onStart() {
        super.onStart();
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity != null && networkCallback == null) {
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(Network network) {
                    requestSync("rede");
                }
            };
            connectivity.registerDefaultNetworkCallback(networkCallback);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
            requestSync("voltar");
        }
    }

    @Override
    protected void onPause() {
        if (web != null) web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override
    protected void onStop() {
        ConnectivityManager connectivity = getSystemService(ConnectivityManager.class);
        if (connectivity != null && networkCallback != null) {
            try {
                connectivity.unregisterNetworkCallback(networkCallback);
            } catch (IllegalArgumentException ignored) {
                // already unregistered
            }
        }
        networkCallback = null;
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
            web = null;
        }
        background.shutdown();
        super.onDestroy();
    }
}
