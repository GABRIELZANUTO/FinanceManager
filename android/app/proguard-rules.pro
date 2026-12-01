# Methods the pages call through window.AndroidApp (MainActivity.Bridge).
-keepclassmembers class app.financas.** {
    @android.webkit.JavascriptInterface <methods>;
}
# Chaquopy brings its own rules for the Python bridge.
