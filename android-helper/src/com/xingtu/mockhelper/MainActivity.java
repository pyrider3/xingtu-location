package com.xingtu.mockhelper;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Companion screen helping Android (HyperOS / OriginOS / ColorOS / AOSP) users configure
 * Xingtu Helper as the Mock Location App and ensuring MockLocationService starts cleanly.
 */
public class MainActivity extends Activity {
    private TextView statusView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        int pad = dp(20);
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, dp(28), pad, pad);
        scroll.addView(root);

        TextView title = new TextView(this);
        title.setText("星图定位助手 v1.2");
        title.setTextSize(24f);
        root.addView(title);

        TextView desc = new TextView(this);
        desc.setText(
            "\n本应用仅用于配合电脑端「星图定位」实现安卓模拟定位与模拟跑步。\n\n" +
            "小米 (HyperOS) / vivo (OriginOS) 必做步骤：\n" +
            "1. 点击下方「打开开发者选项」\n" +
            "2. 滑到底部找到「选择模拟位置信息应用」\n" +
            "3. 选中「星图定位助手」\n" +
            "4. 打开手机「位置信息」总开关，并关闭「WLAN 扫描 / 蓝牙扫描」\n" +
            "5. 建议在电池设置中允许本应用后台无限制运行。"
        );
        desc.setTextSize(14.5f);
        root.addView(desc);

        statusView = new TextView(this);
        statusView.setPadding(0, dp(16), 0, dp(16));
        statusView.setTextSize(14f);
        root.addView(statusView);

        Button devBtn = new Button(this);
        devBtn.setText("1. 打开开发者选项（选模拟位置应用）");
        devBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                try {
                    startActivity(new Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS));
                } catch (Throwable t) {
                    Toast.makeText(MainActivity.this, "请先在 设置→关于手机 中连点版本号 7 次开启开发者选项", Toast.LENGTH_LONG).show();
                }
            }
        });
        root.addView(devBtn);

        Button locBtn = new Button(this);
        locBtn.setText("2. 打开位置信息设置（关 WLAN/蓝牙扫描）");
        locBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                try {
                    startActivity(new Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS));
                } catch (Throwable t) {
                    Toast.makeText(MainActivity.this, "请手动进入 设置 → 位置信息", Toast.LENGTH_SHORT).show();
                }
            }
        });
        root.addView(locBtn);

        Button permBtn = new Button(this);
        permBtn.setText("3. 授予位置与通知权限");
        permBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                requestNeededPermissions();
            }
        });
        root.addView(permBtn);

        setContentView(scroll);
        ensureBridgeStarted();
        refreshStatus();
    }

    @Override
    protected void onResume() {
        super.onResume();
        ensureBridgeStarted();
        refreshStatus();
    }

    private void ensureBridgeStarted() {
        try {
            Intent svc = new Intent(this, MockLocationService.class);
            svc.setAction(MockLocationService.ACTION_START_BRIDGE);
            if (Build.VERSION.SDK_INT >= 26) {
                startForegroundService(svc);
            } else {
                startService(svc);
            }
        } catch (Throwable ignored) {
        }
    }

    private void refreshStatus() {
        boolean fineOk = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
        statusView.setText(fineOk
            ? "状态：定位助手通道已启动 · 请确保开发者选项中已选中「星图定位助手」"
            : "状态：定位助手通道已启动 · 建议点击下方授予位置权限，并在开发者选项中选中本应用");
    }

    private void requestNeededPermissions() {
        String[] perms = Build.VERSION.SDK_INT >= 33
            ? new String[] {
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION,
                Manifest.permission.POST_NOTIFICATIONS
            }
            : new String[] {
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION
            };
        requestPermissions(perms, 101);
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }
}
