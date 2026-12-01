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
import android.widget.TextView;
import android.widget.Toast;

/**
 * Simple companion screen helping Android users select Xingtu Helper as the Mock Location App.
 */
public class MainActivity extends Activity {
    private TextView statusView;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        int pad = dp(20);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, dp(32), pad, pad);

        TextView title = new TextView(this);
        title.setText("星图定位助手");
        title.setTextSize(24f);
        root.addView(title);

        TextView desc = new TextView(this);
        desc.setText(
            "\n本应用仅用于配合电脑端「星图定位」实现安卓模拟定位与模拟跑步。\n\n" +
            "首次使用步骤：\n" +
            "1. 点击下方「打开开发者选项」\n" +
            "2. 找到「选择模拟位置信息应用」\n" +
            "3. 选择「星图定位助手」\n" +
            "4. 保持 USB 调试开启，回到电脑端即可开始模拟。"
        );
        desc.setTextSize(15f);
        root.addView(desc);

        statusView = new TextView(this);
        statusView.setPadding(0, dp(16), 0, dp(16));
        statusView.setTextSize(14f);
        root.addView(statusView);

        Button devBtn = new Button(this);
        devBtn.setText("打开开发者选项");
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

        Button permBtn = new Button(this);
        permBtn.setText("授予位置与通知权限");
        permBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                requestNeededPermissions();
            }
        });
        root.addView(permBtn);

        setContentView(root);
        refreshStatus();
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshStatus();
    }

    private void refreshStatus() {
        boolean fineOk = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
        statusView.setText(fineOk
            ? "状态：位置权限已授予 · 请在开发者选项中将本应用设为模拟位置信息应用"
            : "状态：建议先点击下方按钮授予位置权限，并在开发者选项中选中本应用");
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
