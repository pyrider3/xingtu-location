package com.xingtu.mockhelper;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.location.Location;
import android.location.LocationManager;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Log;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/**
 * Lightweight mock-location foreground service controlled over ADB loopback TCP (127.0.0.1:19876)
 * or explicit intents from the Xingtu Location desktop app.
 */
public class MockLocationService extends Service {
    public static final String ACTION_START_BRIDGE = "com.xingtu.mockhelper.START_BRIDGE";
    public static final String ACTION_SET = "com.xingtu.mockhelper.SET";
    public static final String ACTION_CLEAR = "com.xingtu.mockhelper.CLEAR";
    public static final int BRIDGE_PORT = 19876;

    private static final String TAG = "XingtuMock";
    private static final String CHANNEL_ID = "xingtu_mock_channel";
    private static final int NOTIF_ID = 1091;
    private static final String[] PROVIDERS = new String[] {
        LocationManager.GPS_PROVIDER,
        LocationManager.NETWORK_PROVIDER
    };

    private LocationManager locationManager;
    private Handler mainHandler;
    private volatile boolean active = false;
    private volatile double curLat = 0.0;
    private volatile double curLon = 0.0;
    private volatile double curAlt = 35.0;
    private volatile float curSpeed = 0.0f;
    private volatile float curBearing = 0.0f;
    private volatile float curAccuracy = 3.2f;
    private volatile boolean providersRegistered = false;

    private ServerSocket serverSocket;
    private Thread serverThread;
    private volatile boolean serverRunning = false;

    private final Runnable tickRunnable = new Runnable() {
        @Override
        public void run() {
            if (!active) {
                return;
            }
            try {
                pushCurrentLocation();
            } catch (Throwable t) {
                Log.w(TAG, "tick push error: " + t.getMessage());
            }
            mainHandler.postDelayed(this, 1000L);
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        locationManager = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
        mainHandler = new Handler(Looper.getMainLooper());
        ensureForeground("等待电脑端星图定位指令…");
        startTcpServer();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        startTcpServer();
        if (intent == null) {
            return START_STICKY;
        }
        String action = intent.getAction();
        if (ACTION_SET.equals(action)) {
            double lat = readDoubleExtra(intent, "lat", curLat);
            double lon = readDoubleExtra(intent, "lon", curLon);
            float speed = (float) readDoubleExtra(intent, "speed", 0.0);
            float bearing = (float) readDoubleExtra(intent, "bearing", 0.0);
            float accuracy = (float) readDoubleExtra(intent, "accuracy", 3.2);
            applyLocation(lat, lon, speed, bearing, accuracy);
        } else if (ACTION_CLEAR.equals(action)) {
            clearLocation();
            stopSelf();
            return START_NOT_STICKY;
        } else {
            ensureForeground("星图定位通道已就绪");
        }
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        clearLocation();
        stopTcpServer();
        super.onDestroy();
    }

    private static double readDoubleExtra(Intent intent, String key, double fallback) {
        if (!intent.hasExtra(key)) {
            return fallback;
        }
        Object raw = intent.getExtras() != null ? intent.getExtras().get(key) : null;
        if (raw instanceof Number) {
            return ((Number) raw).doubleValue();
        }
        if (raw instanceof String) {
            try {
                return Double.parseDouble((String) raw);
            } catch (NumberFormatException ignored) {
                return fallback;
            }
        }
        return fallback;
    }

    private void ensureForeground(String subtitle) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (Build.VERSION.SDK_INT >= 26 && nm != null) {
            NotificationChannel ch = new NotificationChannel(
                CHANNEL_ID,
                "星图模拟定位服务",
                NotificationManager.IMPORTANCE_LOW
            );
            ch.setShowBadge(false);
            nm.createNotificationChannel(ch);
        }
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
            ? new Notification.Builder(this, CHANNEL_ID)
            : new Notification.Builder(this);
        Notification notif = builder
            .setContentTitle("星图定位助手")
            .setContentText(subtitle)
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setOngoing(true)
            .build();
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION);
            } else {
                startForeground(NOTIF_ID, notif);
            }
        } catch (Throwable t) {
            Log.w(TAG, "startForeground fallback: " + t.getMessage());
            try {
                startForeground(NOTIF_ID, notif);
            } catch (Throwable ignored) {
                // Keep service running even if foreground location permission wasn't granted yet
            }
        }
    }

    private synchronized String ensureProviders() {
        if (locationManager == null) {
            return "NO_LOCATION_MANAGER";
        }
        if (providersRegistered) {
            return null;
        }
        int registeredCount = 0;
        String lastErr = null;
        for (String provider : PROVIDERS) {
            try {
                try {
                    locationManager.removeTestProvider(provider);
                } catch (Throwable ignored) {
                }
                // POWER_USAGE_LOW = 1, ACCURACY_FINE = 1 (compatible across API 24-36)
                locationManager.addTestProvider(
                    provider,
                    false, // requiresNetwork
                    false, // requiresSatellite
                    false, // requiresCell
                    false, // hasMonetaryCost
                    true,  // supportsAltitude
                    true,  // supportsSpeed
                    true,  // supportsBearing
                    1,     // powerRequirement / powerUsage
                    1      // accuracy
                );
                locationManager.setTestProviderEnabled(provider, true);
                registeredCount++;
            } catch (SecurityException se) {
                lastErr = "MOCK_PERMISSION_DENIED";
            } catch (Throwable t) {
                lastErr = t.getClass().getSimpleName() + ":" + t.getMessage();
            }
        }
        if (registeredCount > 0) {
            providersRegistered = true;
            return null;
        }
        return lastErr != null ? lastErr : "ADD_PROVIDER_FAILED";
    }

    private synchronized String applyLocation(double lat, double lon, float speed, float bearing, float accuracy) {
        String err = ensureProviders();
        if (err != null) {
            return err;
        }
        curLat = lat;
        curLon = lon;
        curSpeed = Math.max(0.0f, speed);
        curBearing = ((bearing % 360.0f) + 360.0f) % 360.0f;
        curAccuracy = Math.max(1.0f, accuracy);
        boolean wasActive = active;
        active = true;
        try {
            pushCurrentLocation();
        } catch (SecurityException se) {
            providersRegistered = false;
            active = false;
            return "MOCK_PERMISSION_DENIED";
        } catch (Throwable t) {
            providersRegistered = false;
            return t.getClass().getSimpleName() + ":" + t.getMessage();
        }
        if (!wasActive) {
            mainHandler.removeCallbacks(tickRunnable);
            mainHandler.postDelayed(tickRunnable, 1000L);
            ensureForeground(String.format(Locale.US, "模拟定位中 %.5f, %.5f", lat, lon));
        }
        return null;
    }

    private synchronized void pushCurrentLocation() {
        if (locationManager == null || !active) {
            return;
        }
        long nowMs = System.currentTimeMillis();
        long nowNs = SystemClock.elapsedRealtimeNanos();
        for (String provider : PROVIDERS) {
            try {
                Location loc = new Location(provider);
                loc.setLatitude(curLat);
                loc.setLongitude(curLon);
                loc.setAltitude(curAlt);
                loc.setAccuracy(curAccuracy);
                loc.setSpeed(curSpeed);
                loc.setBearing(curBearing);
                loc.setTime(nowMs);
                loc.setElapsedRealtimeNanos(nowNs);
                if (Build.VERSION.SDK_INT >= 26) {
                    loc.setBearingAccuracyDegrees(5.0f);
                    loc.setSpeedAccuracyMetersPerSecond(0.5f);
                    loc.setVerticalAccuracyMeters(3.0f);
                }
                locationManager.setTestProviderLocation(provider, loc);
            } catch (IllegalArgumentException ignored) {
                // Provider may not exist on this device
            }
        }
    }

    private synchronized void clearLocation() {
        active = false;
        if (mainHandler != null) {
            mainHandler.removeCallbacks(tickRunnable);
        }
        if (locationManager != null) {
            for (String provider : PROVIDERS) {
                try {
                    locationManager.setTestProviderEnabled(provider, false);
                } catch (Throwable ignored) {
                }
                try {
                    locationManager.removeTestProvider(provider);
                } catch (Throwable ignored) {
                }
            }
        }
        providersRegistered = false;
        ensureForeground("已恢复真实定位");
    }

    private synchronized void startTcpServer() {
        if (serverRunning && serverThread != null && serverThread.isAlive()) {
            return;
        }
        serverRunning = true;
        serverThread = new Thread(new Runnable() {
            @Override
            public void run() {
                try {
                    serverSocket = new ServerSocket(BRIDGE_PORT, 4, InetAddress.getByName("127.0.0.1"));
                    while (serverRunning) {
                        Socket client = serverSocket.accept();
                        handleClient(client);
                    }
                } catch (Throwable t) {
                    Log.w(TAG, "TCP server stopped: " + t.getMessage());
                } finally {
                    serverRunning = false;
                }
            }
        }, "xingtu-tcp-bridge");
        serverThread.setDaemon(true);
        serverThread.start();
    }

    private void stopTcpServer() {
        serverRunning = false;
        try {
            if (serverSocket != null) {
                serverSocket.close();
            }
        } catch (Throwable ignored) {
        }
    }

    private void handleClient(Socket client) {
        try (Socket s = client;
             BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
             BufferedWriter out = new BufferedWriter(new OutputStreamWriter(s.getOutputStream(), StandardCharsets.UTF_8))) {
            String line;
            while ((line = in.readLine()) != null) {
                String trimmed = line.trim();
                if (trimmed.isEmpty()) {
                    continue;
                }
                String reply = dispatchLine(trimmed);
                out.write(reply);
                out.write('\n');
                out.flush();
            }
        } catch (Throwable ignored) {
        }
    }

    private String dispatchLine(String line) {
        String[] parts = line.split("\\s+");
        String cmd = parts[0].toUpperCase(Locale.US);
        if ("PING".equals(cmd)) {
            return "OK PONG";
        }
        if ("SET".equals(cmd) && parts.length >= 3) {
            try {
                double lat = Double.parseDouble(parts[1]);
                double lon = Double.parseDouble(parts[2]);
                float speed = parts.length >= 4 ? Float.parseFloat(parts[3]) : 0.0f;
                float bearing = parts.length >= 5 ? Float.parseFloat(parts[4]) : 0.0f;
                float accuracy = parts.length >= 6 ? Float.parseFloat(parts[5]) : 3.2f;
                String err = applyLocation(lat, lon, speed, bearing, accuracy);
                return err == null ? "OK" : ("ERR " + err);
            } catch (NumberFormatException nfe) {
                return "ERR BAD_ARGS";
            }
        }
        if ("CLEAR".equals(cmd)) {
            clearLocation();
            return "OK";
        }
        return "ERR UNKNOWN_CMD";
    }
}
