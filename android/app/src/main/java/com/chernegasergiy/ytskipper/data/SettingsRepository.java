package com.chernegasergiy.ytskipper.data;

import android.content.Context;
import android.content.SharedPreferences;
import android.preference.PreferenceManager;

public class SettingsRepository {
    public static final String DEFAULT_SERVICE_TYPE = "_yt-skip._tcp.";
    public static final int DEFAULT_PORT = 0;
    public static final int DEFAULT_TIMEOUT_MS = 3000;

    private final SharedPreferences prefs;

    public SettingsRepository(Context context) {
        this.prefs = PreferenceManager.getDefaultSharedPreferences(context);
    }

    public boolean isMdnsEnabled() {
        return prefs.getBoolean("pref_use_mdns", true);
    }

    public String getServiceType() {
        String raw = prefs.getString("pref_service_type", DEFAULT_SERVICE_TYPE);
        if (raw == null || raw.trim().isEmpty()) {
            return DEFAULT_SERVICE_TYPE;
        }
        String trimmed = raw.trim();
        return trimmed.endsWith(".") ? trimmed : trimmed + ".";
    }

    public String getTargetServiceName() {
        String raw = prefs.getString("pref_service_name", "");
        return raw != null ? raw.trim() : "";
    }

    public String getManualHost() {
        String raw = prefs.getString("pref_manual_host", "");
        return raw != null ? raw.trim() : "";
    }

    public int getManualPort() {
        String raw = prefs.getString("pref_manual_port", String.valueOf(DEFAULT_PORT));
        if (raw == null || raw.trim().isEmpty()) {
            return DEFAULT_PORT;
        }
        try {
            int port = Integer.parseInt(raw.trim());
            if (port >= 1 && port <= 65535) {
                return port;
            }
        } catch (NumberFormatException ignored) {
        }
        return DEFAULT_PORT;
    }

    public int getTimeoutMs() {
        try {
            int ms = Integer.parseInt(prefs.getString("pref_timeout_ms", String.valueOf(DEFAULT_TIMEOUT_MS)));
            return Math.max(500, Math.min(15000, ms));
        } catch (NumberFormatException ignored) {
            return DEFAULT_TIMEOUT_MS;
        }
    }

    public boolean isHapticEnabled() {
        return prefs.getBoolean("pref_haptic_feedback", true);
    }

    public boolean isKeepScreenOnEnabled() {
        return prefs.getBoolean("pref_keep_screen_on", false);
    }

    public boolean isDebugToastsEnabled() {
        return prefs.getBoolean("pref_debug_toasts", false);
    }
}
