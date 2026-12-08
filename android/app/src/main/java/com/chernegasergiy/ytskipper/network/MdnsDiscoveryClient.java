package com.chernegasergiy.ytskipper.network;

import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.Looper;

import com.chernegasergiy.ytskipper.data.DiscoveredHost;

import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashMap;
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

    private static final long RESTART_DELAY_MS = 100L;
    private static final long STOP_TIMEOUT_MS = 400L;
    private static final long RESOLVE_RETRY_DELAY_MS = 250L;
    private static final int MAX_RESOLVE_ATTEMPTS = 3;

    private final NsdManager nsdManager;
    private final WifiManager wifiManager;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Listener listener;

    private final Map<String, DiscoveredHost> discoveredHosts = new LinkedHashMap<>();
    private final Queue<NsdServiceInfo> resolveQueue = new ArrayDeque<>();
    private final Map<String, Integer> resolveAttempts = new HashMap<>();

    private WifiManager.MulticastLock multicastLock;
    private NsdManager.DiscoveryListener activeListener;
    private long generation = 0L;
    private boolean running = false;
    private boolean stopping = false;
    private boolean resolving = false;
    private String pendingStartServiceType = null;

    public MdnsDiscoveryClient(Context context, Listener listener) {
        Context appContext = context.getApplicationContext();
        this.nsdManager = (NsdManager) appContext.getSystemService(Context.NSD_SERVICE);
        this.wifiManager = (WifiManager) appContext.getSystemService(Context.WIFI_SERVICE);
        this.listener = listener;
    }

    public synchronized void start(String rawServiceType) {
        if (nsdManager == null) {
            postError("NsdManager unavailable on this device");
            return;
        }

        final long myGen = ++generation;
        String targetType = normalizeServiceType(rawServiceType);
        discoveredHosts.clear();
        resolveQueue.clear();
        resolveAttempts.clear();
        resolving = false;
        running = true;

        acquireMulticastLock();

        if (activeListener != null) {
            pendingStartServiceType = targetType;
            if (!stopping) {
                stopping = true;
                try {
                    nsdManager.stopServiceDiscovery(activeListener);
                } catch (Exception ignored) {
                    activeListener = null;
                    stopping = false;
                    pendingStartServiceType = null;
                    beginDiscoveryLocked(targetType, myGen);
                    return;
                }
            }

            mainHandler.postDelayed(() -> {
                synchronized (MdnsDiscoveryClient.this) {
                    if (running && generation == myGen && stopping && pendingStartServiceType != null) {
                        String nextType = pendingStartServiceType;
                        pendingStartServiceType = null;
                        activeListener = null;
                        stopping = false;
                        beginDiscoveryLocked(nextType, myGen);
                    }
                }
            }, STOP_TIMEOUT_MS);
            return;
        }

        pendingStartServiceType = null;
        beginDiscoveryLocked(targetType, myGen);
    }

    public synchronized void stop() {
        generation++;
        running = false;
        resolving = false;
        pendingStartServiceType = null;
        resolveQueue.clear();
        resolveAttempts.clear();

        if (nsdManager != null && activeListener != null && !stopping) {
            stopping = true;
            try {
                nsdManager.stopServiceDiscovery(activeListener);
            } catch (Exception ignored) {
                activeListener = null;
                stopping = false;
            }
        }
        releaseMulticastLock();
    }

    private void beginDiscoveryLocked(String serviceType, long myGen) {
        if (!running || generation != myGen || nsdManager == null) {
            return;
        }

        NsdManager.DiscoveryListener listenerImpl = new NsdManager.DiscoveryListener() {
            @Override
            public void onDiscoveryStarted(String regType) {
                synchronized (MdnsDiscoveryClient.this) {
                    if (!running || generation != myGen || activeListener != this) {
                        return;
                    }
                }
                mainHandler.post(listener::onDiscoveryStarted);
            }

            @Override
            public void onServiceFound(NsdServiceInfo serviceInfo) {
                synchronized (MdnsDiscoveryClient.this) {
                    if (!running || generation != myGen || activeListener != this) {
                        return;
                    }
                    String foundName = serviceInfo.getServiceName();
                    boolean alreadyQueued = false;
                    if (foundName != null) {
                        for (NsdServiceInfo queued : resolveQueue) {
                            if (foundName.equals(queued.getServiceName())) {
                                alreadyQueued = true;
                                break;
                            }
                        }
                    }
                    if (!alreadyQueued) {
                        resolveQueue.add(serviceInfo);
                    }
                    resolveNextLocked(myGen);
                }
            }

            @Override
            public void onServiceLost(NsdServiceInfo serviceInfo) {
                synchronized (MdnsDiscoveryClient.this) {
                    if (!running || generation != myGen || activeListener != this) {
                        return;
                    }
                    String name = serviceInfo.getServiceName();
                    if (name != null && discoveredHosts.remove(name) != null) {
                        postHostsSnapshotLocked();
                    }
                }
            }

            @Override
            public void onDiscoveryStopped(String serviceType) {
                handleListenerStopped(this);
            }

            @Override
            public void onStartDiscoveryFailed(String failedServiceType, int errorCode) {
                boolean notifyError = false;
                synchronized (MdnsDiscoveryClient.this) {
                    if (activeListener == this) {
                        activeListener = null;
                        stopping = false;
                    }
                    if (generation == myGen) {
                        running = false;
                        resolving = false;
                        pendingStartServiceType = null;
                        resolveQueue.clear();
                        resolveAttempts.clear();
                        releaseMulticastLock();
                        notifyError = true;
                    } else if (running && pendingStartServiceType != null) {
                        String nextType = pendingStartServiceType;
                        long nextGen = generation;
                        pendingStartServiceType = null;
                        mainHandler.postDelayed(() -> {
                            synchronized (MdnsDiscoveryClient.this) {
                                beginDiscoveryLocked(nextType, nextGen);
                            }
                        }, RESTART_DELAY_MS);
                    }
                }
                if (notifyError) {
                    postError("mDNS start failed (" + errorCode + ")");
                }
            }

            @Override
            public void onStopDiscoveryFailed(String failedServiceType, int errorCode) {
                handleListenerStopped(this);
            }
        };

        activeListener = listenerImpl;
        stopping = false;

        try {
            nsdManager.discoverServices(serviceType, NsdManager.PROTOCOL_DNS_SD, listenerImpl);
        } catch (Exception e) {
            if (activeListener == listenerImpl) {
                activeListener = null;
            }
            running = false;
            resolving = false;
            pendingStartServiceType = null;
            resolveQueue.clear();
            resolveAttempts.clear();
            releaseMulticastLock();
            postError(e.getMessage() != null ? e.getMessage() : "mDNS discovery error");
        }
    }

    private void handleListenerStopped(NsdManager.DiscoveryListener stoppedListener) {
        synchronized (this) {
            if (activeListener != stoppedListener) {
                return;
            }
            activeListener = null;
            stopping = false;

            if (running && pendingStartServiceType != null) {
                final String nextType = pendingStartServiceType;
                final long nextGen = generation;
                pendingStartServiceType = null;
                mainHandler.postDelayed(() -> {
                    synchronized (MdnsDiscoveryClient.this) {
                        beginDiscoveryLocked(nextType, nextGen);
                    }
                }, RESTART_DELAY_MS);
            } else if (!running) {
                releaseMulticastLock();
            }
        }
    }

    private void resolveNextLocked(long myGen) {
        if (!running || generation != myGen || resolving || resolveQueue.isEmpty() || nsdManager == null) {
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
                        if (!running || generation != myGen) {
                            return;
                        }
                        resolving = false;
                        String name = next.getServiceName();
                        int attempt = name != null && resolveAttempts.containsKey(name)
                            ? resolveAttempts.get(name)
                            : 0;
                        if (attempt < MAX_RESOLVE_ATTEMPTS) {
                            if (name != null) {
                                resolveAttempts.put(name, attempt + 1);
                            }
                            mainHandler.postDelayed(() -> {
                                synchronized (MdnsDiscoveryClient.this) {
                                    if (running && generation == myGen) {
                                        resolveQueue.add(next);
                                        resolveNextLocked(myGen);
                                    }
                                }
                            }, RESOLVE_RETRY_DELAY_MS);
                        }
                        resolveNextLocked(myGen);
                    }
                }

                @Override
                public void onServiceResolved(NsdServiceInfo serviceInfo) {
                    synchronized (MdnsDiscoveryClient.this) {
                        if (!running || generation != myGen) {
                            return;
                        }
                        resolving = false;
                        String resolvedName = serviceInfo.getServiceName();
                        if (resolvedName != null) {
                            resolveAttempts.remove(resolvedName);
                        }
                        InetAddress hostAddr = serviceInfo.getHost();
                        String hostIp = hostAddr != null ? hostAddr.getHostAddress() : null;
                        int port = serviceInfo.getPort();
                        if (hostIp != null && !hostIp.isEmpty() && port > 0) {
                            String path = extractSkipPath(serviceInfo);
                            DiscoveredHost item = new DiscoveredHost(
                                resolvedName,
                                hostIp,
                                hostAddr,
                                port,
                                path,
                                false
                            );
                            discoveredHosts.put(item.serviceName, item);
                            postHostsSnapshotLocked();
                        }
                        resolveNextLocked(myGen);
                    }
                }
            });
        } catch (Exception ignored) {
            resolving = false;
            resolveNextLocked(myGen);
        }
    }

    private static String extractSkipPath(NsdServiceInfo serviceInfo) {
        Map<String, byte[]> attrs = serviceInfo.getAttributes();
        if (attrs != null && attrs.containsKey("path")) {
            byte[] raw = attrs.get("path");
            if (raw != null && raw.length > 0) {
                return new String(raw, StandardCharsets.UTF_8);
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
