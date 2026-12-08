package com.chernegasergiy.ytskipper.data;

public class DiscoveredHost {
    public final String serviceName;
    public final String host;
    public final int port;
    public final String skipPath;
    public final boolean manual;

    public DiscoveredHost(String serviceName, String host, int port, String skipPath, boolean manual) {
        this.serviceName = serviceName != null ? serviceName : host;
        this.host = host;
        this.port = port;
        if (skipPath == null || skipPath.trim().isEmpty()) {
            this.skipPath = "/skip";
        } else {
            this.skipPath = skipPath.startsWith("/") ? skipPath : "/" + skipPath;
        }
        this.manual = manual;
    }

    public String endpoint() {
        return host + ":" + port;
    }

    public String displayName() {
        if (serviceName != null && !serviceName.trim().isEmpty()) {
            return serviceName;
        }
        return endpoint();
    }
}
