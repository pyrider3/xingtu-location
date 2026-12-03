package com.xingtu.mockhelper;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.location.Location;
import android.location.LocationManager;
import android.location.provider.ProviderProperties;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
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
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Lightweight mock-location foreground service controlled over ADB loopback TCP (127.0.0.1:19876)
 * or explicit intents from the Xingtu Location desktop app.
 * Uses Android 14/15/16-safe specialUse foreground service type, API 31+ ProviderProperties,
 * and 300ms synchronized mock injection across gps, network, and fused providers.
 */
public class MockLocationService extends Service {
    public static final String ACTION_START_BRIDGE = "com.xingtu.mockhelper.START_BRIDGE";
    public static final String ACTION_SET = "com.xingtu.mockhelper.SET";
    public static final String ACTION_CLEAR = "com.xingtu.mockhelper.CLEAR";
    public static final int BRIDGE_PORT = 19876;

    private static final String TAG = "XingtuMock";
    private static final String CHANNEL_ID = "xingtu_mock_channel";
    private static final int NOTIF_ID = 1091;
    // Numeric FGS type constants avoid compile-time mismatches across Android SDK versions
    private static final int FGS_TYPE_LOCATION = 0x00000008;
    private static final int FGS_TYPE_SPECIAL_USE = 0x40000000;
    private static final long TICK_INTERVAL_MS = 300L;
    private static final String[] CANDIDATE_PROVIDERS = new String[] {
        LocationManager.GPS_PROVIDER,
        LocationManager.NETWORK_PROVIDER,
        "fused"
    };

    private LocationManager locationManager;
    private Handler mainHandler;
    private PowerManager.WakeLock wakeLock;
    private final List<String> activeProviders = new ArrayList<>();
    private volatile boolean active = false;
    private volatile double curLat = 0.0;
    private volatile double curLon = 0.0;
    private volatile double curAlt = 35.0;
    private volatile float curSpeed = 0.0f;
    private volatile float curBearing = 0.0f;
    private volatile float curAccuracy = 3.0f;
    private volatile boolean providersRegistered = false;
    private volatile String lastPushErr = "";
    private int tickSeq = 0;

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
                int pushed = pushCurrentLocation();
                if (pushed == 0) {
                    // OEM LocationManager evicted our test providers; re-register automatically
                    if (ensureProviders(true) == null) {
                        pushCurrentLocation();
                    }
                }
            } catch (Throwable t) {
                Log.w(TAG, "tick push error: " + t.getMessage());
            }
            mainHandler.postDelayed(this, TICK_INTERVAL_MS);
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
        ensureForeground(active
            ? String.format(Locale.US, "模拟定位中 %.5f, %.5f", curLat, curLon)
            : "星图定位通道已就绪");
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
            float accuracy = (float) readDoubleExtra(intent, "accuracy", 3.0);
            applyLocation(lat, lon, speed, bearing, accuracy);
        } else if (ACTION_CLEAR.equals(action)) {
            clearLocation();
            stopSelf();
            return START_NOT_STICKY;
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

    private void acquireWakeLock() {
        try {
            if (wakeLock == null) {
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                if (pm != null) {
                    wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "XingtuMock::LocationTick");
                    wakeLock.setReferenceCounted(false);
                }
            }
            if (wakeLock != null && !wakeLock.isHeld()) {
                wakeLock.acquire(4L * 60L * 60L * 1000L);
            }
        } catch (Throwable ignored) {
        }
    }

    private void releaseWakeLock() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
        } catch (Throwable ignored) {
        }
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
            if (Build.VERSION.SDK_INT >= 34) {
                // On Android 14/15/16 (HyperOS 2 / OriginOS 4-5), specialUse starts reliably from ADB
                // without triggering while-in-use background location FGS SecurityException.
                startForeground(NOTIF_ID, notif, FGS_TYPE_SPECIAL_USE);
            } else if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIF_ID, notif, FGS_TYPE_LOCATION);
            } else {
                startForeground(NOTIF_ID, notif);
            }
        } catch (Throwable t) {
            Log.w(TAG, "startForeground primary failed: " + t.getMessage());
            try {
                if (Build.VERSION.SDK_INT >= 29) {
                    startForeground(NOTIF_ID, notif, FGS_TYPE_LOCATION);
                } else {
                    startForeground(NOTIF_ID, notif);
                }
            } catch (Throwable t2) {
                Log.w(TAG, "startForeground location fallback failed: " + t2.getMessage());
                try {
                    startForeground(NOTIF_ID, notif);
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void registerOneProvider(String provider, boolean requireSat) {
        if (Build.VERSION.SDK_INT >= 31) {
            boolean isGps = LocationManager.GPS_PROVIDER.equals(provider);
            ProviderProperties props = new ProviderProperties.Builder()
                .setHasNetworkRequirement(false)
                .setHasSatelliteRequirement(requireSat)
                .setHasCellRequirement(false)
                .setHasMonetaryCost(false)
                .setHasAltitudeSupport(true)
                .setHasSpeedSupport(true)
                .setHasBearingSupport(true)
                .setPowerUsage(isGps ? ProviderProperties.POWER_USAGE_HIGH : ProviderProperties.POWER_USAGE_LOW)
                .setAccuracy(ProviderProperties.ACCURACY_FINE)
                .build();
            locationManager.addTestProvider(provider, props);
        } else {
            locationManager.addTestProvider(
                provider,
                false,      // requiresNetwork
                requireSat, // requiresSatellite
                false,      // requiresCell
                false,      // hasMonetaryCost
                true,       // supportsAltitude
                true,       // supportsSpeed
                true,       // supportsBearing
                1,          // powerRequirement
                1           // accuracy
            );
        }
        locationManager.setTestProviderEnabled(provider, true);
    }

    private synchronized String ensureProviders(boolean force) {
        if (locationManager == null) {
            return "NO_LOCATION_MANAGER";
        }
        if (!force && providersRegistered && !activeProviders.isEmpty()) {
            return null;
        }
        activeProviders.clear();
        String lastErr = null;
        for (String provider : CANDIDATE_PROVIDERS) {
            // "fused" test provider requires Android 12+ (API 31)
            if ("fused".equals(provider) && Build.VERSION.SDK_INT < 31) {
                continue;
            }
            try {
                try {
                    locationManager.removeTestProvider(provider);
                } catch (Throwable ignored) {
                }
                boolean isGps = LocationManager.GPS_PROVIDER.equals(provider);
                registerOneProvider(provider, isGps);
                activeProviders.add(provider);
            } catch (SecurityException se) {
                lastErr = "MOCK_PERMISSION_DENIED";
            } catch (Throwable t) {
                // Retry GPS without satellite requirement if OEM ROM rejects it
                if (LocationManager.GPS_PROVIDER.equals(provider)) {
                    try {
                        registerOneProvider(provider, false);
                        activeProviders.add(provider);
                        continue;
                    } catch (SecurityException se2) {
                        lastErr = "MOCK_PERMISSION_DENIED";
                    } catch (Throwable t2) {
                        lastErr = t2.getClass().getSimpleName() + ":" + t2.getMessage();
                    }
                } else {
                    lastErr = t.getClass().getSimpleName() + ":" + t.getMessage();
                }
            }
        }
        if (!activeProviders.isEmpty()) {
            providersRegistered = true;
            return null;
        }
        providersRegistered = false;
        return lastErr != null ? lastErr : "ADD_PROVIDER_FAILED";
    }

    private synchronized String applyLocation(double lat, double lon, float speed, float bearing, float accuracy) {
        String err = ensureProviders(false);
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
            int pushed = pushCurrentLocation();
            if (pushed == 0) {
                // Providers may have been cleared by ROM; force re-register once and retry
                String reErr = ensureProviders(true);
                if (reErr != null) {
                    active = false;
                    return reErr;
                }
                pushed = pushCurrentLocation();
            }
            if (pushed == 0) {
                providersRegistered = false;
                active = false;
                return lastPushErr.isEmpty() ? "NO_PROVIDER_PUSHED" : ("PUSH_FAILED:" + lastPushErr);
            }
        } catch (SecurityException se) {
            providersRegistered = false;
            active = false;
            return "MOCK_PERMISSION_DENIED";
        } catch (Throwable t) {
            providersRegistered = false;
            active = false;
            return t.getClass().getSimpleName() + ":" + t.getMessage();
        }
        acquireWakeLock();
        if (!wasActive) {
            mainHandler.removeCallbacks(tickRunnable);
            mainHandler.postDelayed(tickRunnable, TICK_INTERVAL_MS);
            ensureForeground(String.format(Locale.US, "模拟定位中 %.5f, %.5f", lat, lon));
        }
        return null;
    }

    private synchronized int pushCurrentLocation() {
        if (locationManager == null || !active || activeProviders.isEmpty()) {
            return 0;
        }
        tickSeq = (tickSeq + 1) & 0x7fffffff;
        long nowMs = System.currentTimeMillis();
        long nowNs = SystemClock.elapsedRealtimeNanos();
        // Tiny sub-meter jitter keeps timestamps and fixes fresh for strict SDKs
        double jitterLat = ((tickSeq % 3) - 1) * 0.0000008;
        double jitterLon = (((tickSeq / 3) % 3) - 1) * 0.0000008;
        float acc = Math.max(1.8f, curAccuracy + ((tickSeq % 5) - 2) * 0.25f);
        int sats = 10 + (tickSeq % 5);
        int pushed = 0;
        lastPushErr = "";

        for (String provider : activeProviders) {
            try {
                Location loc = new Location(provider);
                loc.setLatitude(curLat + jitterLat);
                loc.setLongitude(curLon + jitterLon);
                loc.setAltitude(curAlt);
                loc.setAccuracy(acc);
                loc.setSpeed(curSpeed);
                loc.setBearing(curBearing);
                loc.setTime(nowMs);
                loc.setElapsedRealtimeNanos(nowNs);
                if (Build.VERSION.SDK_INT >= 26) {
                    loc.setBearingAccuracyDegrees(4.5f);
                    loc.setSpeedAccuracyMetersPerSecond(0.4f);
                    loc.setVerticalAccuracyMeters(2.8f);
                }
                Bundle extras = new Bundle();
                extras.putInt("satellites", sats);
                extras.putInt("maxCn0", 38);
                extras.putInt("meanCn0", 31);
                loc.setExtras(extras);
                locationManager.setTestProviderLocation(provider, loc);
                pushed++;
            } catch (SecurityException se) {
                throw se;
            } catch (Throwable t) {
                lastPushErr = provider + ":" + t.getClass().getSimpleName() + ":" + t.getMessage();
                Log.w(TAG, "setTestProviderLocation failed for " + provider + ": " + t.getMessage());
            }
        }
        return pushed;
    }

    private synchronized String joinActiveProviders() {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < activeProviders.size(); i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(activeProviders.get(i));
        }
        return sb.toString();
    }

    private synchronized void clearLocation() {
        active = false;
        releaseWakeLock();
        if (mainHandler != null) {
            mainHandler.removeCallbacks(tickRunnable);
        }
        if (locationManager != null) {
            for (String provider : CANDIDATE_PROVIDERS) {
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
        activeProviders.clear();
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
                    serverSocket = new ServerSocket(BRIDGE_PORT, 8, InetAddress.getByName("127.0.0.1"));
                    while (serverRunning) {
                        final Socket client = serverSocket.accept();
                        Thread worker = new Thread(new Runnable() {
                            @Override
                            public void run() {
                                handleClient(client);
                            }
                        }, "xingtu-tcp-client");
                        worker.setDaemon(true);
                        worker.start();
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
        try (Socket s = client) {
            s.setSoTimeout(30000);
            try (BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.UTF_8));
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
            }
        } catch (Throwable ignored) {
        }
    }

    private String dispatchLine(String line) {
        String[] parts = line.split("\\s+");
        String cmd = parts[0].toUpperCase(Locale.US);
        if ("PING".equals(cmd)) {
            return "OK PONG v3";
        }
        if ("STATUS".equals(cmd)) {
            return "OK active=" + active + " providers=" + joinActiveProviders();
        }
        if ("SET".equals(cmd) && parts.length >= 3) {
            try {
                double lat = Double.parseDouble(parts[1]);
                double lon = Double.parseDouble(parts[2]);
                float speed = parts.length >= 4 ? Float.parseFloat(parts[3]) : 0.0f;
                float bearing = parts.length >= 5 ? Float.parseFloat(parts[4]) : 0.0f;
                float accuracy = parts.length >= 6 ? Float.parseFloat(parts[5]) : 3.0f;
                String err = applyLocation(lat, lon, speed, bearing, accuracy);
                return err == null ? ("OK " + joinActiveProviders()) : ("ERR " + err);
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
