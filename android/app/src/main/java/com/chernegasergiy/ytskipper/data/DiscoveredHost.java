package com.chernegasergiy.ytskipper.data;

import java.net.InetAddress;

public class DiscoveredHost {
    public final String serviceName;
    public final String host;
    public final InetAddress address;
    public final int port;
    public final String skipPath;
    public final boolean manual;

    public DiscoveredHost(String serviceName, String host, int port, String skipPath, boolean manual) {
        this(serviceName, host, null, port, skipPath, manual);
    }

    public DiscoveredHost(
        String serviceName,
        String host,
        InetAddress address,
        int port,
        String skipPath,
        boolean manual
    ) {
        this.serviceName = serviceName != null ? serviceName : host;
        this.host = host;
        this.address = address;
        this.port = port;
        if (skipPath == null || skipPath.trim().isEmpty()) {
            this.skipPath = "/skip";
        } else {
            this.skipPath = skipPath.startsWith("/") ? skipPath : "/" + skipPath;
        }
        this.manual = manual;
    }

    public String endpoint() {
        return (host.indexOf(':') >= 0 ? "[" + host + "]" : host) + ":" + port;
    }

    public String displayName() {
        if (serviceName != null && !serviceName.trim().isEmpty()) {
            return serviceName;
        }
        return endpoint();
    }
}
