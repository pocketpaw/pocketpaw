# Custom domains for Paw Sites

How a site owner puts a published Paw Site on their own domain, what the operator
has to set up once before that works, and how to check and undo it.

This covers the `workers` deploy mode (`PAW_CF_DEPLOY_MODE=workers`), where every
site is its own Worker at `https://paw-site-<id>.<subdomain>.workers.dev`. On the
`wfp` dispatch path a custom domain is still not served; see
`docs/runbooks/2026-06-26-cloudflare-sites-dispatch-setup.md`.

## How it works

Connecting a domain makes two Cloudflare calls against the zone named by
`PAW_CF_ZONE_ID` (the "SaaS zone"):

1. A Cloudflare for SaaS **custom hostname** for the domain. This is what lets
   Cloudflare accept traffic for it and issue its HTTPS certificate (HTTP DCV).
2. A **Worker route** `<domain>/*` pointing at that site's Worker
   (`paw-site-<id>`, or the stored worker name after a rename). This is what makes
   the site answer instead of the fallback origin.

If the route call fails, the hostname is deleted again and the error is shown, so
pressing Add again is always safe. Pressing Add on a domain that is already
connected recreates its route if it is missing. Republishing does not touch the
route: the generated wrangler config has no `routes`, and wrangler only rewrites a
script's routes when its config lists some.

The owner's customer adds one DNS record. They never need a Cloudflare login.

## Owner steps

1. Publish the site. A site that has never been published cannot take a domain,
   because the route has to name a Worker that exists.
2. Open the site, then **Settings > Domains**.
3. Type the hostname, for example `www.example.com`, and press Add. A full URL is
   fine; the page strips the scheme and path.
4. The page shows one record to add where the domain's DNS is managed:

   | Type  | Name              | Value                          |
   |-------|-------------------|--------------------------------|
   | CNAME | `www.example.com` | the CNAME target the page shows |

   - A root domain (`example.com`) cannot hold a plain CNAME at every provider.
     Use ALIAS or ANAME, or CNAME flattening on Cloudflare.
   - If the domain's DNS is on Cloudflare, leave the record **Proxied** (orange
     cloud), as the page says.
5. Wait. The status goes **Pending DNS** (record not seen yet), then **Verifying**
   (certificate being issued), then **Live**. The page re-checks every 15 seconds
   while a domain is unfinished. DNS usually lands within 30 minutes.
6. The apex and `www` are separate domains. Add each one you want. A free site may
   carry one domain plus its `www`; paid tiers are uncapped.

The same actions exist on the API (all under `/api/v1`, `fabric.write` for writes):

- `POST /sites/{site_id}/domains` with `{"hostname": "www.example.com"}`
- `GET /sites/{site_id}/domains`
- `GET /sites/{site_id}/domains/{hostname}/status` (asks Cloudflare and stores it)
- `DELETE /sites/{site_id}/domains/{hostname}`

## Operator setup (once per deployment)

Environment keys on the backend (names only; values live in the secret store):

| Key | Why |
|-----|-----|
| `PAW_CF_DEPLOY_MODE` | `workers` for this path |
| `PAW_CF_ACCOUNT_ID` | the Cloudflare account |
| `PAW_CF_API_TOKEN` | API token, scopes below |
| `PAW_CF_ZONE_ID` | the SaaS zone. Without it every add returns 422 "Cloudflare is not configured" |
| `PAW_CF_CNAME_TARGET` | the hostname customers CNAME to. No default; without it every add returns 422 `sites.cloudflare_unconfigured` |

`PAW_CF_SITES_DOMAIN` is not used by this path.

Token scopes on the SaaS zone: **SSL and Certificates: Edit** (custom hostnames)
and **Workers Routes: Edit** (the route). Missing the second one fails the route
call after the hostname is created; the add rolls the hostname back and shows
Cloudflare's error.

Cloudflare dashboard, on the SaaS zone:

1. Enable **Cloudflare for SaaS** (SSL/TLS > Custom Hostnames). The first 100
   custom hostnames are included.
2. Add a **proxied, originless DNS record** for the fallback origin. Cloudflare's
   example is `AAAA` `100::`, for instance `sites-origin.<zone>`.
3. Set that record as the **fallback origin** on the Custom Hostnames page and wait
   for it to show Active.
4. Pick the CNAME target. It must be a proxied hostname on the SaaS zone; the
   fallback record itself works. Put it in `PAW_CF_CNAME_TARGET`.

Things to know before choosing a test domain:

- Do not add a hostname on the SaaS zone itself as a custom domain. Cloudflare
  does not treat the zone's own names as custom hostnames.
- Cloudflare documents orange-to-orange (a customer whose DNS is also proxied on
  Cloudflare) only between different Cloudflare accounts. A domain on another zone
  in the same account as the SaaS zone is not a documented case, so do not treat
  it as proof that customer domains work.
- An apex domain at a provider without ALIAS or flattening cannot point at us.

## Verify

```bash
# The customer's record points at the CNAME target
dig +short CNAME www.example.com

# The site answers over HTTPS on the custom domain
curl -sI https://www.example.com | head -5

# The same page the workers.dev address serves
curl -s https://www.example.com | head -20
```

Reading the result:

- A normal `200` with the site's HTML: done.
- TLS handshake failure, or an SSL error page: the certificate is not issued yet.
  The status should still read Verifying.
- Cloudflare `522`, `1014` or `1016`: the request reached the fallback origin, or the
  DNS chain is broken. Check that the record is a CNAME to the target (and Proxied
  if the DNS is on Cloudflare), and that the fallback origin is Active.
- Status Live in the panel but the fallback origin answers: the route is missing.
  Press Add again on the same hostname to recreate it.

Operator checks (read-only GETs with the API token):

- `GET /zones/{zone_id}/custom_hostnames?hostname=www.example.com`: `status` and
  `ssl.status` should both be `active`.
- `GET /zones/{zone_id}/workers/routes`: one route `www.example.com/*` with
  `script` set to the site's Worker name.

## Remove

1. In **Settings > Domains**, press Remove on the domain (or call the DELETE
   endpoint). The route goes first, then the custom hostname, then the domain's
   entry in the site's allowed origins. The site stops answering on that domain
   straight away.
2. The customer deletes the CNAME at their DNS provider.

Deleting the site removes its routes and custom hostnames too.
