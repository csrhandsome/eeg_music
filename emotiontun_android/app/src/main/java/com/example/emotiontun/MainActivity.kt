package com.example.emotiontun

import android.os.Bundle
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.appcompat.app.AppCompatActivity

class MainActivity : AppCompatActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        val myWebView: WebView = findViewById(R.id.webView)

        // 启用 JavaScript，这对 p5.js 等现代网页至关重要
        myWebView.settings.javaScriptEnabled = true

        // 设置 WebViewClient 以确保链接在 App 内部打开，而不是跳到外部浏览器
        myWebView.webViewClient = WebViewClient()

        // 加载您的网页！
        // 将这里的 IP 地址换成您自己电脑的真实 IP 地址
        myWebView.loadUrl("http://192.168.5.18:5500")
    }
}
