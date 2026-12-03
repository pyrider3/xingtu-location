package com.xingtu.mockhelper;

import android.location.Location;
import android.location.LocationManager;
import android.location.provider.ProviderProperties;
import android.os.Build;
import android.os.Bundle;
import android.os.IBinder;
import android.os.SystemClock;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/**
 * Shell-context (uid 2000 / com.android.shell) mock-location daemon launched via `app_process`.
 *
 * Advantages on strict OEM ROMs (especially vivo OriginOS 6 with persist.vivo.support.freeze_fgapp=true):
 * 1. Runs as a native shell process under adbd — completely immune to OEM app freezer (fast_freezer / Doze).
 * 2. Injects full android.location.Location fixes (satellites=10..14, maxCn0, meanCn0, altitude, speed,
 *    bearing, vAcc/sAcc/bAcc) at 300ms intervals across gps, network, and fused providers so strict apps
 *    like Amap (高德地图), Tencent Map, and Keep accept the mock GPS fix instead of falling back to Wi-Fi.
 * 3. Communicates over stdin/stdout (zero TCP ports, zero adb forward deadlocks).
 */
public class ShellMockDaemon {
    private static final String SHELL_PKG = "com.android.shell";
    private static final long TICK_INTERVAL_MS = 300L;
    private static final String[] CANDIDATE_PROVIDERS = new String[] {
        LocationManager.GPS_PROVIDER,
        LocationManager.NETWORK_PROVIDER,
        "fused"
    };

    private final Object locService;
    private final Method mAddTestProvider;
    private final Method mRemoveTestProvider;
    private final Method mSetTestProviderEnabled;
    private final Method mSetTestProviderLocation;

    private final List<String> activeProviders = new ArrayList<>();
    private volatile boolean running = true;
    private volatile boolean active = false;
    private volatile boolean providersRegistered = false;
    private volatile double curLat = 0.0;
    private volatile double curLon = 0.0;
    private volatile double curAlt = 35.0;
    private volatile float curSpeed = 0.0f;
    private volatile float curBearing = 0.0f;
    private volatile float curAccuracy = 3.0f;
    private volatile String lastPushErr = "";
    private int tickSeq = 0;

    private ShellMockDaemon() throws Exception {
        Class<?> smClass = Class.forName("android.os.ServiceManager");
        Method getService = smClass.getMethod("getService", String.class);
        IBinder binder = (IBinder) getService.invoke(null, "location");
        if (binder == null) {
            throw new IllegalStateException("NO_LOCATION_SERVICE");
        }
        Class<?> stubClass = Class.forName("android.location.ILocationManager$Stub");
        Method asInterface = stubClass.getMethod("asInterface", IBinder.class);
        locService = asInterface.invoke(null, binder);
        if (locService == null) {
            throw new IllegalStateException("NO_LOCATION_INTERFACE");
        }

        Class<?> cls = locService.getClass();
        mAddTestProvider = findMethod(cls, "addTestProvider");
        mRemoveTestProvider = findMethod(cls, "removeTestProvider");
        mSetTestProviderEnabled = findMethod(cls, "setTestProviderEnabled");
        mSetTestProviderLocation = findMethod(cls, "setTestProviderLocation");
        if (mAddTestProvider == null || mSetTestProviderEnabled == null || mSetTestProviderLocation == null) {
            throw new IllegalStateException("MISSING_ILOCATION_METHODS");
        }
    }

    private static Method findMethod(Class<?> cls, String name) {
        Method best = null;
        for (Method m : cls.getMethods()) {
            if (!name.equals(m.getName())) {
                continue;
            }
            if (best == null || m.getParameterTypes().length > best.getParameterTypes().length) {
                best = m;
            }
        }
        return best;
    }

    private static Throwable unwrap(Throwable t) {
        if (t instanceof InvocationTargetException && t.getCause() != null) {
            return t.getCause();
        }
        return t;
    }

    private void invokeRemove(String provider) {
        if (mRemoveTestProvider == null) {
            return;
        }
        try {
            int n = mRemoveTestProvider.getParameterTypes().length;
            if (n == 3) {
                mRemoveTestProvider.invoke(locService, provider, SHELL_PKG, null);
            } else if (n == 2) {
                mRemoveTestProvider.invoke(locService, provider, SHELL_PKG);
            } else if (n == 1) {
                mRemoveTestProvider.invoke(locService, provider);
            }
        } catch (Throwable ignored) {
        }
    }

    private void invokeAdd(String provider, boolean requireSat) throws Throwable {
        if (Build.VERSION.SDK_INT < 31) {
            throw new UnsupportedOperationException("API_BELOW_31");
        }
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
        try {
            Class<?>[] pt = mAddTestProvider.getParameterTypes();
            if (pt.length == 5) {
                mAddTestProvider.invoke(locService, provider, props, Collections.emptyList(), SHELL_PKG, null);
            } else if (pt.length == 4) {
                mAddTestProvider.invoke(locService, provider, props, SHELL_PKG, null);
            } else if (pt.length == 3) {
                mAddTestProvider.invoke(locService, provider, props, SHELL_PKG);
            } else {
                throw new IllegalStateException("UNSUPPORTED_ADD_SIGNATURE:" + pt.length);
            }
        } catch (InvocationTargetException ite) {
            throw unwrap(ite);
        }
    }

    private void invokeSetEnabled(String provider, boolean enabled) throws Throwable {
        try {
            int n = mSetTestProviderEnabled.getParameterTypes().length;
            if (n == 4) {
                mSetTestProviderEnabled.invoke(locService, provider, enabled, SHELL_PKG, null);
            } else if (n == 3) {
                mSetTestProviderEnabled.invoke(locService, provider, enabled, SHELL_PKG);
            } else if (n == 2) {
                mSetTestProviderEnabled.invoke(locService, provider, enabled);
            } else {
                throw new IllegalStateException("UNSUPPORTED_ENABLED_SIGNATURE:" + n);
            }
        } catch (InvocationTargetException ite) {
            throw unwrap(ite);
        }
    }

    private void invokeSetLocation(String provider, Location loc) throws Throwable {
        try {
            int n = mSetTestProviderLocation.getParameterTypes().length;
            if (n == 4) {
                mSetTestProviderLocation.invoke(locService, provider, loc, SHELL_PKG, null);
            } else if (n == 3) {
                mSetTestProviderLocation.invoke(locService, provider, loc, SHELL_PKG);
            } else if (n == 2) {
                mSetTestProviderLocation.invoke(locService, provider, loc);
            } else {
                throw new IllegalStateException("UNSUPPORTED_SETLOC_SIGNATURE:" + n);
            }
        } catch (InvocationTargetException ite) {
            throw unwrap(ite);
        }
    }

    private synchronized String ensureProviders(boolean force) {
        if (!force && providersRegistered && !activeProviders.isEmpty()) {
            return null;
        }
        activeProviders.clear();
        String lastErr = null;
        for (String provider : CANDIDATE_PROVIDERS) {
            if ("fused".equals(provider) && Build.VERSION.SDK_INT < 31) {
                continue;
            }
            try {
                invokeRemove(provider);
                boolean isGps = LocationManager.GPS_PROVIDER.equals(provider);
                invokeAdd(provider, isGps);
                invokeSetEnabled(provider, true);
                activeProviders.add(provider);
            } catch (SecurityException se) {
                lastErr = "MOCK_PERMISSION_DENIED:" + se.getMessage();
            } catch (Throwable t) {
                if (LocationManager.GPS_PROVIDER.equals(provider)) {
                    try {
                        invokeRemove(provider);
                        invokeAdd(provider, false);
                        invokeSetEnabled(provider, true);
                        activeProviders.add(provider);
                        continue;
                    } catch (SecurityException se2) {
                        lastErr = "MOCK_PERMISSION_DENIED:" + se2.getMessage();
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

    private synchronized int pushCurrentLocation() {
        if (!active || activeProviders.isEmpty()) {
            return 0;
        }
        tickSeq = (tickSeq + 1) & 0x7fffffff;
        long nowMs = System.currentTimeMillis();
        long nowNs = SystemClock.elapsedRealtimeNanos();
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
                invokeSetLocation(provider, loc);
                pushed++;
            } catch (SecurityException se) {
                throw se;
            } catch (Throwable t) {
                lastPushErr = provider + ":" + t.getClass().getSimpleName() + ":" + t.getMessage();
            }
        }
        return pushed;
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
        active = true;
        try {
            int pushed = pushCurrentLocation();
            if (pushed == 0) {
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
            return "MOCK_PERMISSION_DENIED:" + se.getMessage();
        } catch (Throwable t) {
            providersRegistered = false;
            active = false;
            return t.getClass().getSimpleName() + ":" + t.getMessage();
        }
        return null;
    }

    private synchronized void clearLocation() {
        active = false;
        for (String provider : CANDIDATE_PROVIDERS) {
            try {
                invokeSetEnabled(provider, false);
            } catch (Throwable ignored) {
            }
            invokeRemove(provider);
        }
        activeProviders.clear();
        providersRegistered = false;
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

    private String dispatchLine(String line) {
        String[] parts = line.split("\\s+");
        String cmd = parts[0].toUpperCase(Locale.US);
        if ("PING".equals(cmd)) {
            return "OK PONG v4";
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
        if ("QUIT".equals(cmd)) {
            clearLocation();
            running = false;
            return "OK BYE";
        }
        return "ERR UNKNOWN_CMD";
    }

    private void runLoop() throws Exception {
        Thread ticker = new Thread(new Runnable() {
            @Override
            public void run() {
                while (running) {
                    try {
                        Thread.sleep(TICK_INTERVAL_MS);
                    } catch (InterruptedException ie) {
                        break;
                    }
                    if (!running || !active) {
                        continue;
                    }
                    try {
                        int pushed = pushCurrentLocation();
                        if (pushed == 0 && active) {
                            if (ensureProviders(true) == null) {
                                pushCurrentLocation();
                            }
                        }
                    } catch (Throwable ignored) {
                    }
                }
            }
        }, "xingtu-shell-tick");
        ticker.setDaemon(true);
        ticker.start();

        Runtime.getRuntime().addShutdownHook(new Thread(new Runnable() {
            @Override
            public void run() {
                running = false;
                clearLocation();
            }
        }));

        System.out.println("READY v4");
        System.out.flush();

        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String line;
        while (running && (line = in.readLine()) != null) {
            String trimmed = line.trim();
            if (trimmed.isEmpty()) {
                continue;
            }
            String reply = dispatchLine(trimmed);
            System.out.println(reply);
            System.out.flush();
            if (!running) {
                break;
            }
        }
        running = false;
        clearLocation();
    }

    public static void main(String[] args) {
        try {
            ShellMockDaemon daemon = new ShellMockDaemon();
            daemon.runLoop();
            System.exit(0);
        } catch (Throwable t) {
            System.out.println("FATAL " + t.getClass().getSimpleName() + ":" + t.getMessage());
            System.out.flush();
            System.exit(1);
        }
    }
}
