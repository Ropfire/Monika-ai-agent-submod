import sys

old_block = """# ==============================================================================
# Monika Cloud Pod: Web Portal & MAS
# ==============================================================================
monika.homeropfire.duckdns.org {
    handle /vnc* {
        uri strip_prefix /vnc
        reverse_proxy monika-instance:6080
    }
    handle /websockify {
        reverse_proxy monika-instance:6080
    }
    handle /* {
        reverse_proxy monika-portal:7890
    }
}

monika.192.168.0.40.nip.io {
    tls internal
    handle /vnc* {
        uri strip_prefix /vnc
        reverse_proxy monika-instance:6080
    }
    handle /websockify {
        reverse_proxy monika-instance:6080
    }
    handle /* {
        reverse_proxy monika-portal:7890
    }
}"""

new_block = """# ==============================================================================
# Monika Cloud Pod: Web Portal & MAS
# ==============================================================================
monika.homeropfire.duckdns.org {
    handle /vnc* {
        uri strip_prefix /vnc
        reverse_proxy monika-instance:6080
    }
    handle /websockify {
        reverse_proxy monika-instance:6080
    }
    handle /dashboard* {
        reverse_proxy monika-ai-backend:23333
    }
    handle /api/* {
        reverse_proxy monika-ai-backend:23333
    }
    handle /health {
        reverse_proxy monika-ai-backend:23333
    }
    handle /* {
        reverse_proxy monika-portal:7890
    }
}

monika.192.168.0.40.nip.io {
    tls internal
    handle /vnc* {
        uri strip_prefix /vnc
        reverse_proxy monika-instance:6080
    }
    handle /websockify {
        reverse_proxy monika-instance:6080
    }
    handle /dashboard* {
        reverse_proxy monika-ai-backend:23333
    }
    handle /api/* {
        reverse_proxy monika-ai-backend:23333
    }
    handle /health {
        reverse_proxy monika-ai-backend:23333
    }
    handle /* {
        reverse_proxy monika-portal:7890
    }
}

# ==============================================================================
# Monika AI Agent: Dedicated Dashboard & Backend API
# ==============================================================================
monika-ai.homeropfire.duckdns.org, monika-agent.homeropfire.duckdns.org {
    redir / /dashboard 302
    reverse_proxy monika-ai-backend:23333
}

monika-ai.192.168.0.40.nip.io, monika-agent.192.168.0.40.nip.io {
    tls internal
    redir / /dashboard 302
    reverse_proxy monika-ai-backend:23333
}"""

caddy_path = "/opt/selfhost/Caddyfile"
with open(caddy_path, "r", encoding="utf-8") as f:
    text = f.read()

# Нормализуем переводы строк
text_norm = text.replace("\r\n", "\n")
old_block_norm = old_block.replace("\r\n", "\n")
new_block_norm = new_block.replace("\r\n", "\n")

if old_block_norm in text_norm:
    updated = text_norm.replace(old_block_norm, new_block_norm, 1)
    with open("/tmp/Caddyfile.patched", "w", encoding="utf-8") as f:
        f.write(updated)
    print("PATCH_READY")
else:
    print("PATTERN_NOT_FOUND")
    sys.exit(1)
