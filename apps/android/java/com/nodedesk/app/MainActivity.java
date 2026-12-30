package com.nodedesk.app;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONObject;

/**
 * NodeDesk for Android — a thin, dependency-free WebView shell around the
 * NodeDesk web app (apps/web). The server address is entered once and saved
 * on the device; everything else (auth, data, uploads) is the web app itself.
 *
 * No AndroidX / no third-party libraries, so the APK can be built with the
 * raw Android SDK tools (see build.sh).
 */
public class MainActivity extends Activity {

    private static final int FILE_CHOOSER_REQUEST = 1001;
    private static final String PREFS = "nodedesk";
    private static final String KEY_URL = "server_url";
    private static final String KEY_API = "api_url";
    // Default NodeDesk API. Written into the web app's localStorage as
    // "nodedesk_api" (the same key the sign-in screen's Server settings uses).
    private static final String DEFAULT_API = "https://nodedesk-backend.onrender.com";

    private WebView webView;
    private ValueCallback<Uri[]> filePathCallback;
    private String serverHost = "";
    private String apiUrl = DEFAULT_API;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String url = prefs.getString(KEY_URL, "");
        apiUrl = prefs.getString(KEY_API, DEFAULT_API);
        if (url.isEmpty()) {
            showSetup();
        } else {
            showWeb(url);
        }
    }

    private void showSetup() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(56, 140, 56, 56);

        TextView title = new TextView(this);
        title.setText("NodeDesk");
        title.setTextSize(30);
        layout.addView(title);

        TextView hint = new TextView(this);
        hint.setText("Enter the address of your NodeDesk site (the web app), for example\nhttps://your-site.netlify.app");
        hint.setPadding(0, 28, 0, 28);
        layout.addView(hint);

        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setHint("https://your-site.netlify.app");
        layout.addView(input);

        TextView apiLabel = new TextView(this);
        apiLabel.setText("Backend (API) address");
        apiLabel.setPadding(0, 40, 0, 12);
        layout.addView(apiLabel);

        final EditText apiInput = new EditText(this);
        apiInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        apiInput.setText(apiUrl);
        layout.addView(apiInput);

        Button connect = new Button(this);
        connect.setText("Connect");
        connect.setOnClickListener(new Button.OnClickListener() {
            public void onClick(android.view.View v) {
                String url = input.getText().toString().trim();
                if (url.isEmpty()) {
                    return;
                }
                if (!url.startsWith("http://") && !url.startsWith("https://")) {
                    url = "https://" + url;
                }
                String api = apiInput.getText().toString().trim();
                if (!api.isEmpty() && !api.startsWith("http://") && !api.startsWith("https://")) {
                    api = "https://" + api;
                }
                apiUrl = api;
                getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                        .putString(KEY_URL, url)
                        .putString(KEY_API, api)
                        .apply();
                showWeb(url);
            }
        });
        layout.addView(connect);

        setContentView(layout);
    }

    private void showWeb(String url) {
        Uri parsed = Uri.parse(url);
        serverHost = parsed.getHost() == null ? "" : parsed.getHost();

        webView = new WebView(this);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        CookieManager.getInstance().setAcceptCookie(true);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                // Tell the web app which backend to use (same key as Server settings).
                if (apiUrl != null && !apiUrl.isEmpty()) {
                    String js = "try{localStorage.setItem('nodedesk_api'," + JSONObject.quote(apiUrl) + ");}catch(e){}";
                    view.evaluateJavascript(js, null);
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost();
                if (host == null || !host.equalsIgnoreCase(serverHost)) {
                    try {
                        startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    } catch (Exception ignored) {
                    }
                    return true;
                }
                return false;
            }
        });

        // File uploads (invoice PDFs / photos) from <input type="file">.
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                filePathCallback = callback;
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                try {
                    startActivityForResult(Intent.createChooser(intent, "Choose a file"), FILE_CHOOSER_REQUEST);
                } catch (Exception e) {
                    filePathCallback = null;
                    return false;
                }
                return true;
            }
        });

        // Downloads (e.g. the invoice CSV export) open in the system browser.
        webView.setDownloadListener(new android.webkit.DownloadListener() {
            public void onDownloadStart(String downloadUrl, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(downloadUrl)));
                } catch (Exception ignored) {
                }
            }
        });

        ViewGroup.LayoutParams params = new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT);
        webView.setLayoutParams(params);
        setContentView(webView);
        webView.loadUrl(url);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == FILE_CHOOSER_REQUEST) {
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null && data.getData() != null) {
                results = new Uri[]{ data.getData() };
            }
            if (filePathCallback != null) {
                filePathCallback.onReceiveValue(results);
            }
            filePathCallback = null;
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
