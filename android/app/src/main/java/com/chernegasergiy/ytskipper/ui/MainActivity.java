package com.chernegasergiy.ytskipper.ui;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.media.AudioAttributes;
import android.os.Build;
import android.os.Bundle;
import android.os.CombinedVibration;
import android.os.VibrationAttributes;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.os.VibratorManager;
import android.view.HapticFeedbackConstants;
import android.view.Menu;
import android.view.MenuItem;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.TextView;
import android.widget.Toast;

import com.chernegasergiy.ytskipper.R;
import com.chernegasergiy.ytskipper.data.DiscoveredHost;
import com.chernegasergiy.ytskipper.data.SettingsRepository;
import com.chernegasergiy.ytskipper.network.MdnsDiscoveryClient;
import com.chernegasergiy.ytskipper.network.SkipperApiClient;

import java.util.List;
import java.util.Locale;

public class MainActivity extends Activity implements MdnsDiscoveryClient.Listener {
    private SettingsRepository settings;
    private MdnsDiscoveryClient mdnsClient;
    private SkipperApiClient apiClient;

    private TextView tvTargetName;
    private TextView tvConnectionStatus;
    private TextView tvLastResult;
    private Button btnSkipAd;
    private Button btnRescan;
    private Button btnCheckStatus;

    private DiscoveredHost selectedHost;
    private boolean mdnsErrorActive = false;
    private String lastMdnsError = "";

    private final BroadcastReceiver settingsReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (SettingsActivity.ACTION_SETTINGS_CHANGED.equals(intent.getAction())) {
                applyPreferencesAndRestartDiscovery();
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        settings = new SettingsRepository(this);
        apiClient = new SkipperApiClient();
        mdnsClient = new MdnsDiscoveryClient(this, this);

        tvTargetName = findViewById(R.id.tvTargetName);
        tvConnectionStatus = findViewById(R.id.tvConnectionStatus);
        tvLastResult = findViewById(R.id.tvLastResult);
        btnSkipAd = findViewById(R.id.btnSkipAd);
        btnRescan = findViewById(R.id.btnRescan);
        btnCheckStatus = findViewById(R.id.btnCheckStatus);

        if (getActionBar() != null) {
            getActionBar().setTitle(R.string.app_name);
        }

        btnSkipAd.setOnClickListener(v -> triggerSkipAd());
        btnRescan.setOnClickListener(v -> applyPreferencesAndRestartDiscovery());
        btnCheckStatus.setOnClickListener(v -> requestDaemonStatus());

        applyKeepScreenOn();
    }

    @Override
    protected void onStart() {
        super.onStart();
        IntentFilter filter = new IntentFilter(SettingsActivity.ACTION_SETTINGS_CHANGED);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(settingsReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(settingsReceiver, filter);
        }
        applyPreferencesAndRestartDiscovery();
    }

    @Override
    protected void onStop() {
        super.onStop();
        try {
            unregisterReceiver(settingsReceiver);
        } catch (IllegalArgumentException ignored) {
        }
        mdnsClient.stop();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (apiClient != null) {
            apiClient.shutdown();
        }
    }

    private void applyKeepScreenOn() {
        if (settings.isKeepScreenOnEnabled()) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    private void applyPreferencesAndRestartDiscovery() {
        applyKeepScreenOn();
        mdnsErrorActive = false;
        lastMdnsError = "";

        if (settings.isMdnsEnabled()) {
            selectedHost = null;
            updateTargetUi();
            mdnsClient.start(settings.getServiceType());
        } else {
            mdnsClient.stop();
            selectManualFallbackIfConfigured();
            updateTargetUi();
        }
    }

    private void selectManualFallbackIfConfigured() {
        String host = settings.getManualHost();
        int port = settings.getManualPort();
        if (!host.isEmpty() && port > 0) {
            selectedHost = new DiscoveredHost(
                getString(R.string.target_manual),
                host,
                port,
                "/skip",
                true
            );
        } else {
            selectedHost = null;
        }
    }

    private DiscoveredHost applyPortOverride(DiscoveredHost host) {
        int overridePort = settings.getManualPort();
        if (overridePort > 0 && overridePort != host.port) {
            return new DiscoveredHost(
                host.serviceName,
                host.host,
                host.address,
                overridePort,
                host.skipPath,
                host.manual
            );
        }
        return host;
    }

    private static DiscoveredHost findMatchingHost(List<DiscoveredHost> hosts, String filter) {
        if (hosts.isEmpty()) {
            return null;
        }
        if (filter.isEmpty()) {
            return hosts.get(0);
        }
        String needle = filter.toLowerCase(Locale.US);
        for (DiscoveredHost h : hosts) {
            if (h.serviceName.toLowerCase(Locale.US).equals(needle)) {
                return h;
            }
        }
        for (DiscoveredHost h : hosts) {
            if (h.serviceName.toLowerCase(Locale.US).contains(needle)) {
                return h;
            }
        }
        return null;
    }

    private void updateTargetUi() {
        if (selectedHost == null && mdnsErrorActive) {
            selectManualFallbackIfConfigured();
        }

        if (selectedHost != null) {
            tvTargetName.setText(selectedHost.displayName());
            String statusLine = selectedHost.manual
                ? getString(R.string.status_manual_mode, selectedHost.endpoint())
                : getString(R.string.status_mdns_connected, selectedHost.endpoint());
            tvConnectionStatus.setText(statusLine);
            if (getActionBar() != null) {
                getActionBar().setSubtitle(selectedHost.endpoint());
            }
            btnSkipAd.setEnabled(true);
            return;
        }

        if (mdnsErrorActive) {
            tvTargetName.setText(R.string.target_none);
            tvConnectionStatus.setText(getString(R.string.status_mdns_error, lastMdnsError));
        } else if (settings.isMdnsEnabled()) {
            tvTargetName.setText(R.string.target_searching);
            String filter = settings.getTargetServiceName();
            if (!filter.isEmpty()) {
                tvConnectionStatus.setText(getString(R.string.status_searching_named_mdns, filter));
            } else {
                tvConnectionStatus.setText(getString(R.string.status_searching_mdns, settings.getServiceType()));
            }
        } else {
            tvTargetName.setText(R.string.target_none);
            if (!settings.getManualHost().isEmpty() && settings.getManualPort() == 0) {
                tvConnectionStatus.setText(R.string.status_manual_port_required);
            } else {
                tvConnectionStatus.setText(R.string.status_mdns_disabled);
            }
        }

        if (getActionBar() != null) {
            getActionBar().setSubtitle(null);
        }
        btnSkipAd.setEnabled(resolveActiveTarget() != null);
    }

    private DiscoveredHost resolveActiveTarget() {
        if (selectedHost != null) {
            return selectedHost;
        }
        String manualHost = settings.getManualHost();
        int manualPort = settings.getManualPort();
        if (!manualHost.isEmpty() && manualPort > 0) {
            return new DiscoveredHost(
                getString(R.string.target_manual),
                manualHost,
                manualPort,
                "/skip",
                true
            );
        }
        return null;
    }

    private void triggerSkipAd() {
        DiscoveredHost target = resolveActiveTarget();
        if (target == null) {
            Toast.makeText(this, R.string.toast_no_target, Toast.LENGTH_SHORT).show();
            return;
        }

        performHapticFeedbackIfEnabled(btnSkipAd);
        btnSkipAd.setEnabled(false);
        tvLastResult.setText(R.string.result_sending);

        apiClient.sendSkip(target, settings.getTimeoutMs(), result -> {
            btnSkipAd.setEnabled(true);
            String message;
            if (result.ok) {
                int pct = (int) Math.round(result.confidence * 100.0);
                String tmpl = !result.template.isEmpty() ? result.template : "skip";
                message = getString(
                    result.dryRun ? R.string.result_dry_run_match : R.string.result_skipped,
                    tmpl,
                    pct
                );
            } else if (result.httpCode == 404 && "skip_button_not_found".equals(result.reason)) {
                message = getString(R.string.result_not_found);
            } else {
                String detail = !result.error.isEmpty()
                    ? result.error
                    : (!result.reason.isEmpty() ? result.reason : "HTTP " + result.httpCode);
                message = getString(R.string.result_error, detail);
            }
            tvLastResult.setText(message);
            showDebugToastIfEnabled(message);
        });
    }

    private void requestDaemonStatus() {
        DiscoveredHost target = resolveActiveTarget();
        if (target == null) {
            Toast.makeText(this, R.string.toast_no_target, Toast.LENGTH_SHORT).show();
            return;
        }

        tvLastResult.setText(R.string.result_checking_status);
        apiClient.fetchStatus(target, settings.getTimeoutMs(), result -> {
            String message;
            if (result.ok) {
                String mode = getString(
                    result.dryRun ? R.string.result_daemon_dry_run : R.string.result_daemon_live
                );
                message = getString(R.string.result_daemon_status, result.version, mode, result.skipCount);
            } else {
                message = getString(R.string.result_error, result.error);
            }
            tvLastResult.setText(message);
            showDebugToastIfEnabled(message);
        });
    }

    @SuppressWarnings("deprecation")
    private void performHapticFeedbackIfEnabled(View sourceView) {
        if (!settings.isHapticEnabled()) {
            return;
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                VibratorManager vibratorManager =
                    (VibratorManager) getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                if (vibratorManager != null) {
                    Vibrator defaultVibrator = vibratorManager.getDefaultVibrator();
                    if (defaultVibrator != null && defaultVibrator.hasVibrator()) {
                        VibrationEffect effect =
                            VibrationEffect.createOneShot(50L, VibrationEffect.DEFAULT_AMPLITUDE);
                        VibrationAttributes attributes =
                            VibrationAttributes.createForUsage(VibrationAttributes.USAGE_ALARM);
                        defaultVibrator.vibrate(effect, attributes);
                        return;
                    }
                }
            } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                VibratorManager vibratorManager =
                    (VibratorManager) getSystemService(Context.VIBRATOR_MANAGER_SERVICE);
                if (vibratorManager != null) {
                    Vibrator defaultVibrator = vibratorManager.getDefaultVibrator();
                    if (defaultVibrator != null && defaultVibrator.hasVibrator()) {
                        VibrationEffect effect =
                            VibrationEffect.createOneShot(50L, VibrationEffect.DEFAULT_AMPLITUDE);
                        VibrationAttributes attributes = new VibrationAttributes.Builder()
                            .setUsage(VibrationAttributes.USAGE_ALARM)
                            .build();
                        vibratorManager.vibrate(
                            CombinedVibration.createParallel(effect),
                            attributes
                        );
                        return;
                    }
                }
            } else {
                Vibrator vibrator = (Vibrator) getSystemService(Context.VIBRATOR_SERVICE);
                if (vibrator != null && vibrator.hasVibrator()) {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        AudioAttributes audioAttributes = new AudioAttributes.Builder()
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .setUsage(AudioAttributes.USAGE_ALARM)
                            .build();
                        vibrator.vibrate(
                            VibrationEffect.createOneShot(50L, VibrationEffect.DEFAULT_AMPLITUDE),
                            audioAttributes
                        );
                    } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                        AudioAttributes audioAttributes = new AudioAttributes.Builder()
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .setUsage(AudioAttributes.USAGE_ALARM)
                            .build();
                        vibrator.vibrate(50L, audioAttributes);
                    } else {
                        vibrator.vibrate(50L);
                    }
                    return;
                }
            }
        } catch (RuntimeException ignored) {
        }

        if (sourceView != null) {
            sourceView.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        }
    }

    private void showDebugToastIfEnabled(String text) {
        if (settings.isDebugToastsEnabled()) {
            Toast.makeText(this, getString(R.string.toast_action_debug, text), Toast.LENGTH_SHORT).show();
        }
    }

    @Override
    public void onDiscoveryStarted() {
        mdnsErrorActive = false;
        updateTargetUi();
    }

    @Override
    public void onHostsUpdated(List<DiscoveredHost> hosts) {
        mdnsErrorActive = false;
        String filter = settings.getTargetServiceName();
        DiscoveredHost match = findMatchingHost(hosts, filter);
        if (match != null) {
            selectedHost = applyPortOverride(match);
        } else {
            selectedHost = null;
            if (filter.isEmpty()) {
                selectManualFallbackIfConfigured();
            }
        }
        updateTargetUi();
    }

    @Override
    public void onDiscoveryError(String message) {
        mdnsErrorActive = true;
        lastMdnsError = message;
        updateTargetUi();
    }

    @Override
    public boolean onCreateOptionsMenu(Menu menu) {
        getMenuInflater().inflate(R.menu.main_menu, menu);
        return true;
    }

    @Override
    public boolean onOptionsItemSelected(MenuItem item) {
        int id = item.getItemId();
        if (id == R.id.action_settings) {
            startActivity(new Intent(this, SettingsActivity.class));
            return true;
        } else if (id == R.id.action_about) {
            new AlertDialog.Builder(this)
                .setTitle(R.string.about_title)
                .setMessage(R.string.about_message)
                .setPositiveButton(android.R.string.ok, null)
                .show();
            return true;
        }
        return super.onOptionsItemSelected(item);
    }
}
