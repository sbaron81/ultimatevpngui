"""Navegadores que os plugins aceitam abrir para o login SAML.

O perfil escolhe só um nome desta lista: se pudesse apontar para qualquer
programa, um perfil recebido de terceiros executaria o que quisesse. A
mesma lista existe em scripts/openfortivpn.sh.
"""
BROWSERS = (
    "xdg-open", "firefox", "firefox-esr", "google-chrome", "google-chrome-stable",
    "chromium", "chromium-browser", "brave-browser", "microsoft-edge", "opera",
    "vivaldi",
)
