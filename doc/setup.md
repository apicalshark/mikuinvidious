# MikuInvidious Setup & Development Guide

This guide provides instructions for setting up MikuInvidious for production using Docker, or for local development.

---

## 1. Prerequisites & Key Tools

Before you begin, ensure your system has the following tools installed. These are required for both local development and manual installation.

### System Dependencies (Linux/Debian/Ubuntu)

```bash
sudo apt update
sudo apt install python3 python3-venv git curl
```

### Key Tools & Installation Links

- **Python 3.15+**: Required for the backend.
- **uv**: The recommended Python package manager. Install it via:
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```
  *Or via pip: `pip install uv`*
- **Redis**: Required for caching, ticket storage, and rate limiting. [Install Guide](https://redis.io/docs/latest/operate/oss_and_stack/install/archive/install-redis/install-redis-on-linux/)
- **Caddy**: High-performance reverse proxy. [Install Guide](https://caddyserver.com/docs/install)
- **Node.js v18+ & npm**: Required for building CSS and frontend tools. [Install Guide](https://nodejs.org/en/download/package-manager)

---

## 2. Local Development

If you intend to contribute to MikuInvidious or modify the source code, follow these steps to set up your hacking environment.

### Setup Steps

1. **Install Dependencies:**
   ```bash
   uv sync
   npm install
   ```

2. **Frontend Assets:**
   The project uses Tailwind CSS. To build the CSS file:
   ```bash
   npm run build:css
   ```

3. **Running the Test Suite:**
   ```bash
   npm test
   ```

4. **Running in Debug Mode:**
   For development, it's recommended to enable debug mode for auto-reloading and detailed error messages:
   ```bash
   QUART_DEBUG=true uv run python/main.py
   ```

5. **Linting and Formatting:**
   Before submitting changes, ensure your code follows the project's style:
   ```bash
   # Lint everything
   npm run lint
   
   # Automatically format everything
   npm run format
   ```

---

## 3. Docker Deployment (Recommended for Production)

This is the easiest and most stable way to run MikuInvidious. It includes the core services (Redis, Caddy) pre-configured; an optional Cloudflare WARP SOCKS5 proxy can be set up separately via `tools/warp/`.

### Prerequisites

- **Docker** and **Docker Compose** installed.
- A domain name (if using HTTPS).
- Ports **80**, **443 (TCP/UDP)** open on your firewall.

### Quick Start

1. **Clone the repository:**

   ```bash
   git clone https://github.com/apicalshark/mikuinvidious
   cd mikuinvidious
   ```

2. **Configure `compose.yml`:**
   Update the `SITE_URL` in the `app` service to your domain:

   ```yaml
   environment:
     - SITE_URL=https://yourdomain.com
   ```

3. **Configure `Caddyfile`:**
   Change the first line to your domain name:

   ```caddy
   yourdomain.com {
       handle /static/* {
           root * /usr/share/caddy
           file_server
       }
       reverse_proxy app:8080
   }
   ```

4. **Launch:**

   ```bash
   docker compose up -d
   ```

### SSL Management

Caddy handles SSL/TLS certificates automatically by default.

- **Automatic SSL (Recommended):** Caddy will automatically obtain and renew certificates from Let's Encrypt or ZeroSSL. Simply use your domain name in the `Caddyfile`.
- **Manual Certificates:** If you have existing certificates, mount them in `compose.yml` and update `Caddyfile` with the `tls` directive.

**Important Note on HTTP/3 (QUIC):**
It is recommended to **disable HTTP/3** in Caddy if you experience `ERR_QUIC_PROTOCOL_ERROR` during video playback. This is often caused by how modern browsers handle 206 Partial Content via QUIC when proxying media streams. You can disable it by adding the following to the top of your `Caddyfile`:

```caddy
{
    servers {
        protocols h1 h2
    }
}
```

### Outbound Egress Filtering (SSRF Defense-in-Depth)

Raw-socket media streaming routes (`CdnConnection` across `/proxy/video/`, `/proxy/live_hls`, and `/proxy/dash/`) pin their TCP connections directly to validated public IPs. Pooled `httpx` routes (cover image proxying under `/proxy/pic/` and subtitle fetching under `/res/subtitle/`) keep standard HTTP/2 connection pooling without socket pinning, so production deployments should enforce host-level egress filtering to block outbound connections from the `app` container to private, loopback, and link-local ranges (RFC 1918, RFC 3927, RFC 4193).

With the default `compose.yml` bridge subnet (`172.30.0.0/24`), apply the following `DOCKER-USER` rules on the Docker host (permitting established replies and intra-bridge `redis` traffic on `172.30.0.0/24`, while dropping all other outbound private/loopback/link-local destinations):

#### `iptables` / `ip6tables`

```bash
# Allow established/related replies and intra-bridge traffic (app <-> redis/caddy)
sudo iptables -I DOCKER-USER 1 -s 172.30.0.0/24 -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
sudo iptables -I DOCKER-USER 2 -s 172.30.0.0/24 -d 172.30.0.0/24 -j RETURN

# Block outbound RFC 1918, loopback, and link-local ranges from miku_net
for cidr in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 127.0.0.0/8 169.254.0.0/16; do
  sudo iptables -I DOCKER-USER 3 -s 172.30.0.0/24 -d "$cidr" -j DROP
done

# IPv6 (if Docker IPv6 networking is enabled on miku_net)
for cidr6 in ::1/128 fc00::/7 fe80::/10; do
  sudo ip6tables -I DOCKER-USER 1 -d "$cidr6" -m conntrack --ctstate NEW -j DROP
done
```

#### `nftables`

```nft
table inet miku_egress {
    chain forward {
        type filter hook forward priority -10; policy accept;
        ip saddr 172.30.0.0/24 ct state established,related accept
        ip saddr 172.30.0.0/24 ip daddr 172.30.0.0/24 accept
        ip saddr 172.30.0.0/24 ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 127.0.0.0/8, 169.254.0.0/16 } drop
        ip6 daddr { ::1/128, fc00::/7, fe80::/10 } ct state new drop
    }
}
```

> **Note:** If you route upstream traffic through a host-local proxy such as Cloudflare WARP (`socks5://127.0.0.1:1080` or host-gateway IP), add an explicit allow rule for that proxy's IP and port before the `DROP` rules.

---

## 4. Manual Installation (Development/Advanced)

This approach provides direct control over the environment but requires manual configuration of all dependencies.

### Step 1: Install and Configure Dependencies

1. **Redis:** Ensure it is running on port `6379`.
2. **Caddy:**
   - Create a `Caddyfile` in the project root:
     ```caddy
     :8000 {
         handle /static/* {
             root * ./static
             file_server
         }
         reverse_proxy localhost:8888
     }
     ```
   - Start Caddy: `caddy start`

### Step 2: Set Up the Application

1. **Clone and Sync:**
   ```bash
   git clone https://github.com/apicalshark/mikuinvidious
   cd mikuinvidious
   uv sync
   ```
2. **Build TailwindCSS (optional):**
   ```bash
   npm run build:css
   ```
3. **Configure:**
   ```bash
   cp config.toml.sample config.toml
   ```
   Edit `config.toml`:
   - Set `site_url` in `[site]` to `http://localhost:8888` for direct HTTP access, or `http://localhost:8000` through the Caddy configuration above. Use your public HTTPS URL when deploying with TLS; the scheme controls the default Secure session cookie setting.
   - Set `secret_key` in `[server]` (or `QUART_SECRET_KEY` env var) so sessions survive restarts.
   - Ensure `redis_url = "redis://localhost:6379"` in `[redis]`.
   - Configure `proxy_url` in `[proxy]` if you are using a SOCKS5/HTTP proxy.

### Step 3: Run

```bash
uv run python/main.py
```

The application will be available at `http://localhost:8888` (or port 8000 via Caddy).

---

## 5. Configuration

For detailed information on all configuration options, see [configuration.md](./configuration.md).

**Tip (Authentication):** If you need to access 1080P or premium features, fill in your Bilibili Cookies in the `[credential]` section of `config.toml` and set `use_cred = true`.

---

## 6. Maintenance

- **View Logs (Docker):** `docker compose logs -f app`
- **View Logs (Caddy):** `docker compose logs -f caddy`
- **Update Application (Docker):**
  ```bash
  git pull
  docker compose up -d --build
  ```
- **Update Application (Manual):**
  ```bash
  git pull
  uv sync
  ```
- **Upgrading from a version with `/history`:** `docker compose up -d --build` does not recreate the `redis` container. To clear any remaining `miku_hist_*` keys immediately instead of waiting for their 30-day TTL to expire, recreate Redis (`docker compose up -d --force-recreate redis` in the default ephemeral setup) or delete the keys directly (`redis-cli --scan --pattern 'miku_hist_*' | xargs -r redis-cli DEL`).
