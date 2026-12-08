package com.chernegasergiy.ytskipper.network;

import android.os.Handler;
import android.os.Looper;

import com.chernegasergiy.ytskipper.data.DiscoveredHost;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Socket;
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
        try {
            HttpResponse response = request(target, "POST", target.skipPath, timeoutMs);
            int code = response.code;
            String body = response.body;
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
        }
    }

    private static StatusResult executeStatus(DiscoveredHost target, int timeoutMs) {
        try {
            HttpResponse response = request(target, "GET", "/status", timeoutMs);
            int code = response.code;
            String body = response.body;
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
        }
    }

    private static final class HttpResponse {
        final int code;
        final String body;

        HttpResponse(int code, String body) {
            this.code = code;
            this.body = body;
        }
    }

    /**
     * Sends a bodyless HTTP/1.1 request over a plain socket to the resolved {@link InetAddress},
     * so link-local IPv6 addresses with a zone (fe80::...%wlan0) work, unlike URL-based clients.
     */
    private static HttpResponse request(DiscoveredHost target, String method, String path, int timeoutMs)
        throws IOException {
        InetAddress address = target.address != null ? target.address : InetAddress.getByName(target.host);
        String hostHeader = target.host;
        int zone = hostHeader.indexOf('%');
        if (zone >= 0) {
            hostHeader = hostHeader.substring(0, zone);
        }
        if (hostHeader.indexOf(':') >= 0) {
            hostHeader = "[" + hostHeader + "]";
        }

        try (Socket socket = new Socket()) {
            socket.connect(new InetSocketAddress(address, target.port), timeoutMs);
            socket.setSoTimeout(timeoutMs);

            String request = method + " " + path + " HTTP/1.1\r\n"
                + "Host: " + hostHeader + ":" + target.port + "\r\n"
                + "Content-Length: 0\r\n"
                + "Connection: close\r\n"
                + "\r\n";
            OutputStream out = socket.getOutputStream();
            out.write(request.getBytes(StandardCharsets.US_ASCII));
            out.flush();

            BufferedReader reader = new BufferedReader(
                new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8)
            );
            String statusLine = reader.readLine();
            String[] parts = statusLine != null ? statusLine.split(" ", 3) : new String[0];
            if (parts.length < 2 || !parts[0].startsWith("HTTP/")) {
                throw new IOException("Malformed HTTP response: " + statusLine);
            }
            int code = Integer.parseInt(parts[1]);

            String line;
            while ((line = reader.readLine()) != null && !line.isEmpty()) {
                // Skip headers; the daemon closes the connection after the body.
            }
            StringBuilder body = new StringBuilder();
            while ((line = reader.readLine()) != null) {
                body.append(line);
            }
            return new HttpResponse(code, body.toString());
        }
    }

    private static String formatError(Exception e) {
        String msg = e.getMessage();
        return (msg != null && !msg.trim().isEmpty()) ? msg : e.getClass().getSimpleName();
    }
}
