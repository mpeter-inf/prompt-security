# Publishing the browser UIs through the Sophos WAF

The Sophos Firewall (web server protection / WAF) publishes the **browser UIs** of the lab to test clients:
`demo`, `chat`, `agentic`, `code`, `employees` and `redteam` (UI). The machine endpoints `mcp.`, `llm.`, `git.` and the
red teaming target API `redteam…/v1/` are **not** published – nginx answers requests from the WAF with 403.

```
test client ──HTTPS──▶ Sophos WAF (certificate signed by the lab CA) ──HTTPS──▶ nginx 10.50.50.10:443 ──▶ portal / modules
                        X-Forwarded-For                                   real client IP, lab login
```

## 1 · Lab root CA on the Sophos

Only the certificate `pki/root/root-ca.crt` – never `root-ca.key`.

1. Copy it to the admin PC: `scp prompt@10.50.50.10:/home/prompt/prompt-security/pki/root/root-ca.crt C:\pslab\root-ca.crt`
2. Compare the fingerprint with `openssl x509 -in pki/root/root-ca.crt -noout -fingerprint -sha1` on the VM.
3. Sophos: **Certificates → tab Certificate authorities → Add** – name `PS-Lab-Root-CA`, format PEM, the file, no
   private key. (Uploaded under *Certificates* instead it shows "Certificate authority: invalid or not installed".)

## 2 · HTTPS certificate for the WAF

The certificate must contain every published name as SAN.

**A · CSR on the Sophos (key stays on the Sophos, preferred)**

1. Sophos: **Certificates → Add → Generate certificate signing request**, CN `demo.worklabs-acme.de`, SANs
   `demo`, `chat`, `agentic`, `code`, `employees`, `redteam` (each `.worklabs-acme.de`), RSA 2048/3072. Download it.
2. Copy it to the VM: `scp C:\pslab\sophos-waf.csr prompt@10.50.50.10:/home/prompt/prompt-security/pki/csr/sophos-waf.csr`
3. On the VM, with the root CA key temporarily in `pki/root/root-ca.key`:
   `./pki/scripts/03-sign-csr.sh pki/csr/sophos-waf.csr 365`, then `shred -u pki/root/root-ca.key`.
   (DER instead of PEM: `openssl req -inform DER -in pki/csr/sophos-waf.csr -out pki/csr/sophos-waf.csr` first.)
4. Sophos: **edit the CSR entry** and upload `pki/issued/sophos-waf.crt` (PEM). "Upload certificate" as a new entry
   asks for a private key – that is the wrong place.

**B · Key on the VM, PKCS#12 import (if the CSR entry cannot be completed)**

```bash
./pki/scripts/02-create-key-csr.sh sophos-waf demo.worklabs-acme.de chat.worklabs-acme.de agentic.worklabs-acme.de \
    code.worklabs-acme.de employees.worklabs-acme.de redteam.worklabs-acme.de
./pki/scripts/03-sign-csr.sh pki/csr/sophos-waf.csr 365
openssl pkcs12 -export -inkey pki/private/sophos-waf.key -in pki/issued/sophos-waf.crt -certfile pki/root/root-ca.crt \
    -name sophos-waf -keypbe PBE-SHA1-3DES -certpbe PBE-SHA1-3DES -macalg sha1 -out ~/sophos-waf.p12
```

Sophos: **Certificates → Add → Upload certificate**, format PKCS#12, export password. Afterwards delete
`~/sophos-waf.p12`, `pki/private/sophos-waf.key` and the root CA key on the VM (`shred -u`) and the `.p12` on the PC.

## 3 · WAF rule

| Setting | Value |
|---|---|
| Web server | `10.50.50.10`, port 443, **Encrypted (HTTPS)** (verify with `PS-Lab-Root-CA` if offered) |
| Hosted address / port | interface the test clients reach, 443, HTTPS with the certificate from step 2 |
| Domains | `demo`, `chat`, `agentic`, `code`, `employees`, `redteam` (`.worklabs-acme.de`) |
| Pass host header | **on** – nginx routes by host name |
| Allowed client networks | only the test networks |
| Protection policy | without (or with relaxed) filter rules – the lab test cases contain SQL, XSS and jailbreak strings on purpose; the WAF must not block them before Prompt Security sees them |

DNS for the test clients: the lab names resolve to the **hosted address of the Sophos**. The jump host can keep
resolving to `10.50.50.10`.

## 4 · Lab side

1. `.env`: `LAB_WAF_IP=<address the Sophos uses towards 10.50.50.10>`, then `docker compose up -d nginx`.
   nginx takes the real client address from `X-Forwarded-For` only for requests from this address (lab login lockout
   and logs per user, not per WAF) and answers requests from it on `mcp.`, `llm.`, `git.` and `redteam…/v1/` with 403.
2. Firewall of the VM – HTTPS from the WAF, SSH stays limited to the jump host:
   `sudo JUMP_IP=10.30.50.10 WAF_IP=<same address> ./deployment/ubuntu/configure-firewall.sh`

## 5 · Verification

| From | Request | Expected |
|---|---|---|
| test client | `https://demo.worklabs-acme.de` | login page via the WAF, no certificate warning (lab CA trusted on the client) |
| test client | after login `chat.`, `code.`, `employees.`, `redteam.` | open without a second login |
| test client | `https://mcp.worklabs-acme.de/mcp`, `https://llm.worklabs-acme.de/v1/models` | not published (WAF) or 403 |
| VM | `docker compose logs --tail 20 nginx` | client addresses of the test clients, not the WAF address |
| jump host | VS Code MCP servers, Continue | unchanged (direct to the VM) |
