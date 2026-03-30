# AWS CloudFront + Kinesis Firehose Integration Guide

Detailed integration guide for capturing HTTP request logs from AWS CloudFront via Amazon Kinesis Data Firehose.

---

## How It Works

AWS CloudFront can stream real-time access logs to Amazon Kinesis Data Firehose, which in turn delivers batched log payloads to an HTTPS endpoint. The Deep Presence CloudFront adapter receives these Firehose deliveries and normalises them into the unified schema.

The data flow:

1. **CloudFront Real-Time Logs** are enabled on the client's CloudFront distribution, configured to publish to a Kinesis Data Stream.
2. A **Kinesis Data Firehose** delivery stream reads from the Kinesis Data Stream and delivers records to the Deep Presence ingestion endpoint via HTTP.
3. The ingestion service receives the Firehose delivery payload at `POST /v1/logs/cloudfront`, extracts the log records, and routes them through the CloudFront adapter.
4. Each record is normalised to the unified 37-field schema.

### Key characteristics

- **Edge-level capture**: CloudFront real-time logs include all requests processed by the CDN edge, including cache HITs.
- **Managed pipeline**: AWS handles batching, retry, and delivery guarantees via Firehose.
- **No code deployment on the CDN**: all configuration is done via the AWS Console or CLI/Terraform.
- **API key authentication**: the Firehose HTTP endpoint configuration includes the API key as a custom header.

---

## Fields Captured

The adapter expects 17 fields in the following order. **When configuring CloudFront Real-Time Logs, select these fields in exactly this order.** If the field order differs, the adapter will detect a header row (if present) and remap automatically.

| Position | CloudFront Field | Unified Schema Field | Description |
|----------|-----------------|---------------------|-------------|
| 0 | `timestamp` | `timestamp` | Request timestamp (Unix epoch seconds with fractional, e.g., `1711641121.847`) |
| 1 | `c-ip` | `client_ip` | Visitor's IP address |
| 2 | `sc-status` | `status_code` | HTTP response status code |
| 3 | `sc-bytes` | `response_bytes` | Response size in bytes (`-` if unavailable) |
| 4 | `cs-method` | `method` | HTTP method (GET, POST, HEAD, etc.) |
| 5 | `cs(Host)` | `host` | Request Host header |
| 6 | `cs-uri-stem` | `path` | URL path (if it contains `?`, the adapter splits path and query) |
| 7 | `cs-uri-query` | `query_string` | Query string without leading `?` (`-` if none) |
| 8 | `cs(User-Agent)` | `user_agent` | User-Agent string (URL-encoded by CloudFront; the adapter decodes automatically) |
| 9 | `cs(Referer)` | `referer` | HTTP Referer header (`-` if none) |
| 10 | `x-edge-result-type` | `cache_status` | Cache result: Hit, Miss, RefreshHit, Error, LimitExceeded, etc. |
| 11 | `x-edge-request-id` | `cdn_headers` | Unique CloudFront request identifier (stored in `cdn_headers.x_edge_request_id`) |
| 12 | `x-edge-location` | `cdn_headers` | CloudFront edge PoP code (stored in `cdn_headers.x_edge_location`) |
| 13 | `cs-protocol` | (not mapped) | `http` or `https` — no dedicated unified field |
| 14 | `cs-protocol-version` | `http_version` | HTTP protocol version (e.g., `HTTP/2.0`) |
| 15 | `cs(Accept-Language)` | `accept_language` | Accept-Language header (`-` if none) |
| 16 | `time-to-first-byte` | `response_time_ms` | TTFB in seconds — converted to integer milliseconds by the adapter |

### Important notes

- **User-Agent is URL-encoded**: CloudFront percent-encodes User-Agent strings (spaces as `%20`, parentheses as `%28`/`%29`, etc.). The adapter decodes them automatically using `urllib.parse.unquote`.
- **`-` means missing**: CloudFront uses the literal string `-` for absent/empty values. The adapter converts these to `None` (or `""` for User-Agent, `0` for TTFB).
- **No Sec-Fetch-\* headers**: CloudFront real-time logs do not include Sec-Fetch-Site, Sec-Fetch-Dest, or Sec-Fetch-Mode. These fields remain `None` and are not enriched.
- **No country code**: CloudFront does not provide the client's country natively. Country and ASN are resolved server-side via GeoIP/ASN enrichment.
- **No CDN bot score**: CloudFront does not provide a bot score. The `cdn_bot_score` field remains `None`.
- **Header row detection**: If the first line of a Firehose delivery contains CloudFront field names (e.g., `timestamp\tc-ip\tsc-status\t...`), the adapter treats it as a header row, builds a dynamic field mapping, and skips it. This makes the adapter resilient to field reordering.

---

## Client Setup Flow

### Step 1: Enable CloudFront Real-Time Logs

1. Open the **AWS CloudFront Console**.
2. Navigate to the target distribution.
3. Go to **Telemetry > Real-time log configurations**.
4. Click **Create configuration**.
5. Select the fields to include (see the Fields Captured table above).
6. Set the **sampling rate** to 100% (to capture all requests, including cache HITs).
7. Under **Endpoint**, select or create a **Kinesis Data Stream**.
8. Save the configuration and attach it to the distribution's cache behaviors.

### Step 2: Create a Kinesis Data Firehose Delivery Stream

1. Open the **Amazon Kinesis Console**.
2. Click **Create delivery stream**.
3. Source: select the **Kinesis Data Stream** created in Step 1.
4. Destination: select **HTTP Endpoint**.
5. Configure the HTTP endpoint:
   - **Endpoint URL**: `https://logs.deeppresence.com/v1/logs/cloudfront`
   - **Access key**: your Deep Presence API key (prefix `dp_live_`). Firehose sends this via the `X-Amz-Firehose-Access-Key` header automatically.
   - **Content encoding**: enable gzip compression.
   - **Buffer size**: 1 MiB (recommended; maximum 10 MiB for the ingestion endpoint).
   - **Buffer interval**: 60 seconds (minimum).
6. Configure an **S3 backup bucket** for failed deliveries (required by Firehose).
7. Create the delivery stream.

### Step 3: Verify

1. Generate traffic to the CloudFront distribution.
2. Wait 1-2 minutes for the first Firehose delivery.
3. Check the Deep Presence dashboard for incoming records.
4. In the Firehose console, check the **Monitoring** tab for delivery metrics and error rates.

### Step 4: Done

The pipeline runs continuously. CloudFront pushes logs to Kinesis, Firehose delivers to the ingestion endpoint. No further maintenance is required unless the distribution configuration changes.

---

## Troubleshooting

### No records appearing in dashboard

- Verify the CloudFront real-time log configuration is **attached to at least one cache behavior** on the distribution.
- Check that the Kinesis Data Stream is receiving records (CloudWatch metrics: `IncomingRecords`).
- Check that the Firehose delivery stream is active and the HTTP endpoint URL is correct.
- Verify the API key is valid.

### Firehose delivery errors

- **HTTP 401**: invalid API key. Update the access key in the Firehose HTTP endpoint configuration.
- **HTTP 413**: payload too large. Reduce the Firehose buffer size.
- **HTTP 5xx**: ingestion service error. Firehose will retry automatically. Check the S3 backup bucket for failed records.
- Check the Firehose **Error Logs** in CloudWatch for detailed error messages.

### Missing fields in records

- Ensure the real-time log configuration includes all required fields. Fields not included in the configuration will not be present in the Firehose delivery.
- Some fields (e.g., custom request headers) require explicit inclusion in the real-time log configuration.

### Delayed data

- Firehose buffers records based on the configured buffer size and interval. With a 60-second buffer interval, expect up to ~90 seconds of delay.
- To reduce latency, decrease the buffer interval (minimum 60 seconds for HTTP endpoints) or decrease the buffer size.

### Cost considerations

- **CloudFront real-time logs**: charged per log line published (~$0.01 per 1 million log lines).
- **Kinesis Data Stream**: charged per shard-hour and per PUT payload unit.
- **Kinesis Firehose**: charged per GB of data delivered.
- For high-traffic sites (10M+ requests/day), estimate costs before enabling. The typical cost for a site with 1M requests/day is under $5/month for the full pipeline.
