// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

void security_fixtures(void *tls, void *client, char *output, const char *text,
    struct options *config)
{
    // ruleid: c.no-disabled-peer-verification
    mbedtls_ssl_conf_authmode(tls, MBEDTLS_SSL_VERIFY_NONE);
    // ok: c.no-disabled-peer-verification
    mbedtls_ssl_conf_authmode(tls, MBEDTLS_SSL_VERIFY_REQUIRED);
    // ruleid: c.no-disabled-peer-verification
    SSL_set_verify(tls, SSL_VERIFY_NONE, callback);
    // ok: c.no-disabled-peer-verification
    SSL_set_verify(tls, SSL_VERIFY_PEER, callback);
    // ruleid: c.no-disabled-peer-verification
    curl_easy_setopt(client, CURLOPT_SSL_VERIFYPEER, 0);
    // ok: c.no-disabled-peer-verification
    curl_easy_setopt(client, CURLOPT_SSL_VERIFYPEER, 1);
    // ok: c.no-skipped-hostname-verification
    unrelated_options numeric_options = { .sample_rate = 1 };
    // ruleid: c.no-skipped-hostname-verification
    config->skip_cert_common_name_check = true;
    // ruleid: c.no-skipped-hostname-verification
    config->skip_cert_common_name_check = 1;
    // ok: c.no-skipped-hostname-verification
    config->skip_cert_common_name_check = false;
    // ruleid: c.no-skipped-hostname-verification
    options.skip_cert_common_name_check = true;
    // ruleid: c.no-skipped-hostname-verification
    options.skip_cert_common_name_check = 1;
    // ok: c.no-skipped-hostname-verification
    options.skip_cert_common_name_check = false;
    // ruleid: c.no-skipped-hostname-verification
    client_options unsafe_host = { .skip_cert_common_name_check = true };
    // ruleid: c.no-skipped-hostname-verification
    client_options unsafe_integer_host = { .skip_cert_common_name_check = 1 };
    // ok: c.no-skipped-hostname-verification
    client_options safe_host = { .skip_cert_common_name_check = false };
    // ruleid: c.no-skipped-hostname-verification
    options.skip_common_name = true;
    // ruleid: c.no-skipped-hostname-verification
    options.skip_common_name = 1;
    // ok: c.no-skipped-hostname-verification
    options.skip_common_name = false;
    // ruleid: c.no-skipped-hostname-verification
    tls_options unsafe_tls = { .skip_common_name = true };
    // ok: c.no-skipped-hostname-verification
    tls_options safe_tls = { .skip_common_name = false };
    // ruleid: c.no-skipped-hostname-verification
    curl_easy_setopt(client, CURLOPT_SSL_VERIFYHOST, 0);
    // ok: c.no-skipped-hostname-verification
    curl_easy_setopt(client, CURLOPT_SSL_VERIFYHOST, 2);
    // ruleid: c.no-cleartext-http-client
    config->transport_type = HTTP_TRANSPORT_OVER_TCP;
    // ruleid: c.no-cleartext-http-client
    options.transport_type = HTTP_TRANSPORT_OVER_TCP;
    // ok: c.no-cleartext-http-client
    options.transport_type = HTTP_TRANSPORT_OVER_SSL;
    // ruleid: c.no-cleartext-http-client
    client_options unsafe_transport = { .transport_type = HTTP_TRANSPORT_OVER_TCP };
    // ok: c.no-cleartext-http-client
    client_options safe_transport = { .transport_type = HTTP_TRANSPORT_OVER_SSL };
    // ruleid: c.no-unbounded-formatting
    gets(output);
    // ruleid: c.no-unbounded-formatting
    sprintf(output, "%s", text);
    // ruleid: c.no-unbounded-formatting
    vsprintf(output, "%s", arguments);
    // ok: c.no-unbounded-formatting
    snprintf(output, 32, "%s", text);
    // ruleid: c.no-shell-execution
    system(text);
    // ruleid: c.no-shell-execution
    popen(text, "r");
    // ok: c.no-shell-execution
    parse_command(text);
    // ruleid: c.no-secret-logging
    ESP_LOGI("fixture", "%s", config->satellite_token);
    // ruleid: c.no-secret-logging
    ESP_LOGE("fixture", "%s", options.wifi_password);
    // ruleid: c.no-secret-logging
    ESP_LOGD("fixture", "%s", token);
    // ok: c.no-secret-logging
    ESP_LOGI("fixture", "Authentication rejected");
}

void firmware_write_fixtures(void* partition, void* data)
{
    // ruleid: c.no-raw-firmware-write
    esp_flash_write(partition, data, 0, 4096);
    // ruleid: c.no-raw-firmware-write
    spi_flash_write(0, data, 4096);
    // ruleid: c.no-raw-firmware-write
    esp_partition_write(partition, 0, data, 4096);
    // ruleid: c.no-raw-firmware-write
    esp_partition_write_raw(partition, 0, data, 4096);
    // ok: c.no-raw-firmware-write
    esp_ota_write(transaction, data, 4096);
}
