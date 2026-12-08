package com.chernegasergiy.ytskipper.network;

import android.os.Handler;
import android.os.Looper;

import com.chernegasergiy.ytskipper.data.DiscoveredHost;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class SkipperApiClient {
    public static class SkipResult {
        public final int httpCode;
        public final boolean ok;
        public final boolean dryRun;
        public final String template;
        public final double confidence;
        public final String reason;
        public final String error;

        public SkipResult(
            int httpCode,
            boolean ok,
            boolean dryRun,
            String template,
            double confidence,
            String reason,
            String error
        ) {
            this.httpCode = httpCode;
            this.ok = ok;
            this.dryRun = dryRun;
            this.template = template;
            this.confidence = confidence;
            this.reason = reason;
            this.error = error;
        }
    }

    public static class StatusResult {
        public final boolean ok;
        public final String version;
        public final String templates;
        public final boolean dryRun;
        public final int skipCount;
        public final String error;

        public StatusResult(
            boolean ok,
            String version,
            String templates,
            boolean dryRun,
            int skipCount,
            String error
        ) {
            this.ok = ok;
            this.version = version;
            this.templates = templates;
            this.dryRun = dryRun;
            this.skipCount = skipCount;
            this.error = error;
        }
    }

    public interface SkipCallback {
        void onComplete(SkipResult result);
    }

    public interface StatusCallback {
        void onComplete(StatusResult result);
    }

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    public void sendSkip(DiscoveredHost target, int timeoutMs, SkipCallback callback) {
        executor.execute(() -> {
            SkipResult result = executeSkip(target, timeoutMs);
            mainHandler.post(() -> callback.onComplete(result));
        });
    }

    public void fetchStatus(DiscoveredHost target, int timeoutMs, StatusCallback callback) {
        executor.execute(() -> {
            StatusResult result = executeStatus(target, timeoutMs);
            mainHandler.post(() -> callback.onComplete(result));
        });
    }

    public void shutdown() {
        executor.shutdownNow();
    }

    private static SkipResult executeSkip(DiscoveredHost target, int timeoutMs) {
        HttpURLConnection conn = null;
        try {
            URL url = new URL("http", target.host, target.port, target.skipPath);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("POST");
            conn.setConnectTimeout(timeoutMs);
            conn.setReadTimeout(timeoutMs);
            conn.setDoOutput(true);
            conn.setFixedLengthStreamingMode(0);
            conn.connect();

            int code = conn.getResponseCode();
            String body = readStream(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            JSONObject json = body.isEmpty() ? new JSONObject() : new JSONObject(body);

            boolean ok = json.optBoolean("ok", code >= 200 && code < 300);
            boolean dryRun = json.optBoolean("dry_run", false);
            String reason = json.optString("reason", "");
            String error = json.optString("error", "");

            String template = "";
            double confidence = 0.0;
            JSONObject detection = json.optJSONObject("detection");
            if (detection != null) {
                template = detection.optString("template", "");
                confidence = detection.optDouble("confidence", 0.0);
            }

            return new SkipResult(code, ok, dryRun, template, confidence, reason, error);
        } catch (Exception e) {
            return new SkipResult(0, false, false, "", 0.0, "", formatError(e));
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static StatusResult executeStatus(DiscoveredHost target, int timeoutMs) {
        HttpURLConnection conn = null;
        try {
            URL url = new URL("http", target.host, target.port, "/status");
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(timeoutMs);
            conn.setReadTimeout(timeoutMs);
            conn.connect();

            int code = conn.getResponseCode();
            String body = readStream(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            if (code < 200 || code >= 300) {
                return new StatusResult(false, "", "", false, 0, "HTTP " + code);
            }
            JSONObject json = new JSONObject(body);
            String version = json.optString("version", "0.1.0");
            boolean dryRun = json.optBoolean("dry_run", false);
            int skipCount = json.optInt("skip_count", 0);

            StringBuilder tmplBuilder = new StringBuilder();
            JSONArray templatesArr = json.optJSONArray("templates");
            if (templatesArr != null) {
                for (int i = 0; i < templatesArr.length(); i++) {
                    if (i > 0) {
                        tmplBuilder.append(", ");
                    }
                    tmplBuilder.append(templatesArr.optString(i));
                }
            }
            return new StatusResult(true, version, tmplBuilder.toString(), dryRun, skipCount, "");
        } catch (Exception e) {
            return new StatusResult(false, "", "", false, 0, formatError(e));
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static String readStream(InputStream stream) throws IOException {
        if (stream == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder();
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
            String line;
            while ((line = reader.readLine()) != null) {
                sb.append(line);
            }
        }
        return sb.toString();
    }

    private static String formatError(Exception e) {
        String msg = e.getMessage();
        return (msg != null && !msg.trim().isEmpty()) ? msg : e.getClass().getSimpleName();
    }
}
