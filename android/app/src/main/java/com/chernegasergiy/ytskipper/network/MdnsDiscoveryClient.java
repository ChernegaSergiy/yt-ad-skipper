package com.chernegasergiy.ytskipper.network;

import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;

import com.chernegasergiy.ytskipper.data.DiscoveredHost;

import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Queue;

public class MdnsDiscoveryClient {
    public interface Listener {
        void onDiscoveryStarted();
        void onHostsUpdated(List<DiscoveredHost> hosts);
        void onDiscoveryError(String message);
    }

    private final NsdManager nsdManager;
    private final WifiManager wifiManager;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Listener listener;

    private final Map<String, DiscoveredHost> discoveredHosts = new LinkedHashMap<>();
    private final Queue<NsdServiceInfo> resolveQueue = new ArrayDeque<>();

    private WifiManager.MulticastLock multicastLock;
    private NsdManager.DiscoveryListener discoveryListener;
    private boolean running = false;
    private boolean resolving = false;
    private String activeServiceType = "_yt-skip._tcp.";

    public MdnsDiscoveryClient(Context context, Listener listener) {
        Context appContext = context.getApplicationContext();
        this.nsdManager = (NsdManager) appContext.getSystemService(Context.NSD_SERVICE);
        this.wifiManager = (WifiManager) appContext.getSystemService(Context.WIFI_SERVICE);
        this.listener = listener;
    }

    public synchronized void start(String rawServiceType) {
        stop();
        if (nsdManager == null) {
            postError("NsdManager unavailable on this device");
            return;
        }

        activeServiceType = normalizeServiceType(rawServiceType);
        discoveredHosts.clear();
        resolveQueue.clear();
        resolving = false;
        running = true;

        acquireMulticastLock();

        discoveryListener = new NsdManager.DiscoveryListener() {
            @Override
            public void onDiscoveryStarted(String regType) {
                mainHandler.post(listener::onDiscoveryStarted);
            }

            @Override
            public void onServiceFound(NsdServiceInfo serviceInfo) {
                synchronized (MdnsDiscoveryClient.this) {
                    if (!running) {
                        return;
                    }
                    resolveQueue.add(serviceInfo);
                    resolveNextLocked();
                }
            }

            @Override
            public void onServiceLost(NsdServiceInfo serviceInfo) {
                synchronized (MdnsDiscoveryClient.this) {
                    String name = serviceInfo.getServiceName();
                    if (name != null && discoveredHosts.remove(name) != null) {
                        postHostsSnapshotLocked();
                    }
                }
            }

            @Override
            public void onDiscoveryStopped(String serviceType) {
            }

            @Override
            public void onStartDiscoveryFailed(String serviceType, int errorCode) {
                synchronized (MdnsDiscoveryClient.this) {
                    stopInternalLocked();
                }
                postError("mDNS start failed (" + errorCode + ")");
            }

            @Override
            public void onStopDiscoveryFailed(String serviceType, int errorCode) {
            }
        };

        try {
            nsdManager.discoverServices(activeServiceType, NsdManager.PROTOCOL_DNS_SD, discoveryListener);
        } catch (Exception e) {
            stopInternalLocked();
            postError(e.getMessage() != null ? e.getMessage() : "mDNS discovery error");
        }
    }

    public synchronized void stop() {
        stopInternalLocked();
    }

    private void stopInternalLocked() {
        running = false;
        resolving = false;
        resolveQueue.clear();
        if (nsdManager != null && discoveryListener != null) {
            try {
                nsdManager.stopServiceDiscovery(discoveryListener);
            } catch (Exception ignored) {
            }
            discoveryListener = null;
        }
        releaseMulticastLock();
    }

    private void resolveNextLocked() {
        if (!running || resolving || resolveQueue.isEmpty() || nsdManager == null) {
            return;
        }
        NsdServiceInfo next = resolveQueue.poll();
        if (next == null) {
            return;
        }
        resolving = true;
        try {
            nsdManager.resolveService(next, new NsdManager.ResolveListener() {
                @Override
                public void onResolveFailed(NsdServiceInfo serviceInfo, int errorCode) {
                    synchronized (MdnsDiscoveryClient.this) {
                        resolving = false;
                        resolveNextLocked();
                    }
                }

                @Override
                public void onServiceResolved(NsdServiceInfo serviceInfo) {
                    synchronized (MdnsDiscoveryClient.this) {
                        resolving = false;
                        if (running) {
                            InetAddress hostAddr = serviceInfo.getHost();
                            String hostIp = hostAddr != null ? hostAddr.getHostAddress() : null;
                            int port = serviceInfo.getPort();
                            if (hostIp != null && !hostIp.isEmpty() && port > 0) {
                                String path = extractSkipPath(serviceInfo);
                                DiscoveredHost item = new DiscoveredHost(
                                    serviceInfo.getServiceName(),
                                    hostIp,
                                    hostAddr,
                                    port,
                                    path,
                                    false
                                );
                                discoveredHosts.put(item.serviceName, item);
                                postHostsSnapshotLocked();
                            }
                            resolveNextLocked();
                        }
                    }
                }
            });
        } catch (Exception ignored) {
            resolving = false;
            resolveNextLocked();
        }
    }

    private static String extractSkipPath(NsdServiceInfo serviceInfo) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            Map<String, byte[]> attrs = serviceInfo.getAttributes();
            if (attrs != null && attrs.containsKey("path")) {
                byte[] raw = attrs.get("path");
                if (raw != null && raw.length > 0) {
                    return new String(raw, StandardCharsets.UTF_8);
                }
            }
        }
        return "/skip";
    }

    private static String normalizeServiceType(String raw) {
        if (raw == null || raw.trim().isEmpty()) {
            return "_yt-skip._tcp.";
        }
        String value = raw.trim();
        if (value.endsWith(".local.")) {
            value = value.substring(0, value.length() - ".local".length());
        } else if (value.endsWith(".local")) {
            value = value.substring(0, value.length() - ".local".length()) + ".";
        }
        if (!value.endsWith(".")) {
            value = value + ".";
        }
        return value;
    }

    private void postHostsSnapshotLocked() {
        List<DiscoveredHost> snapshot = new ArrayList<>(discoveredHosts.values());
        mainHandler.post(() -> listener.onHostsUpdated(snapshot));
    }

    private void postError(String message) {
        mainHandler.post(() -> listener.onDiscoveryError(message));
    }

    private void acquireMulticastLock() {
        if (wifiManager == null) {
            return;
        }
        try {
            if (multicastLock == null) {
                multicastLock = wifiManager.createMulticastLock("yt_ad_skipper_mdns");
                multicastLock.setReferenceCounted(false);
            }
            if (!multicastLock.isHeld()) {
                multicastLock.acquire();
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseMulticastLock() {
        try {
            if (multicastLock != null && multicastLock.isHeld()) {
                multicastLock.release();
            }
        } catch (Exception ignored) {
        }
    }
}
