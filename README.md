# UltimateVPNGUI

Gerenciador de VPNs para Linux, com ícone na bandeja do sistema, que conecta
**várias VPNs ao mesmo tempo** e de **tipos diferentes**: OpenVPN,
FortiClient SSL, FortiClient SSL + SAML e FortiClient IPsec + SAML. Cada tipo
de VPN é um plugin (um script), então é fácil acrescentar outros.

![Janela principal](docs/screenshots/main-window.png)

## Recursos

- **Ícone na bandeja** com duas versões: escudo verde quando há alguma VPN
  conectada e cinza quando não há nenhuma. O menu do ícone conecta e
  desconecta cada VPN.
- **Várias VPNs simultâneas**, independentes, cada uma com seu próprio
  processo e log.
- **Janela de gerenciamento** com menu, barra de ferramentas (Conectar,
  Desconectar, Adicionar, Editar, Copiar, Buscar, Excluir, Logs), lista
  agrupada por tipo com status em tempo real, gateway e usuário, busca
  (Ctrl+F), menu de contexto e duplo clique para conectar/desconectar.
- **Formulário de cadastro para cada tipo de VPN**:
  - **OpenVPN**: importa um arquivo `.ovpn`, com usuário e senha opcionais.
  - **FortiClient SSL**: gateway, porta, certificado, usuário, senha e realm
    (via `openfortivpn`).
  - **FortiClient SSL + SAML**: login SSO no navegador
    (`openfortivpn --saml-login`).
  - **FortiClient IPsec + SAML**: tela no estilo do FortiClient oficial
    (gateway, PSK, SSO, fases 1 e 2); o túnel IKEv2 é feito pelo próprio app
    via strongSwan.
- **Painel de detalhes** da conexão ativa: hora de início, tempo ativo,
  interface e tráfego, mais as abas Logs (atualiza sozinha), Rotas e
  Conectividade (ping em IPs de teste definidos no perfil).
- **Perfis em arquivos de texto** (`chave = valor`), gravados com
  permissão `0600`.

![Cadastro IPsec + SAML](docs/screenshots/ipsec-form.png)

## Pré-requisitos

- Linux com ambiente gráfico e suporte a ícones de bandeja (AppIndicator).
  No GNOME puro, instale a extensão *AppIndicator and KStatusNotifierItem
  Support* (o Ubuntu já vem com ela).
- Python 3.10 ou mais recente, com PyGObject (GTK 3), AppIndicator (ou
  Ayatana AppIndicator) e libnotify.
- `sudo`: os clientes de VPN rodam como root (veja
  [Privilégios](#privilégios-e-segurança)).
- Para cada tipo de VPN que for usar:

  | Tipo | Requisito |
  |---|---|
  | OpenVPN | `openvpn` |
  | FortiClient SSL | `openfortivpn` |
  | FortiClient SSL + SAML | `openfortivpn` 1.20 ou mais recente (opção `--saml-login`) e um navegador |
  | FortiClient IPsec + SAML | strongSwan com `swanctl`/VICI e plugins EAP, `systemd` e um navegador |

Os comandos abaixo são para Debian/Ubuntu (testado no Ubuntu 26.04). Em
outras distribuições, instale os pacotes equivalentes.

## Instalação

**1. Baixe o projeto**

```bash
git clone https://github.com/sbaron81/ultimatevpngui.git
cd ultimatevpngui
```

**2. Instale as dependências do app**

```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-notify-0.7 \
                 gir1.2-ayatanaappindicator3-0.1 iproute2 procps
```

**3. Instale os clientes de VPN (plugins OpenVPN e FortiClient SSL)**

Instale só os que for usar:

```bash
sudo apt install openfortivpn openvpn
```

Libere esses clientes no `sudo` sem senha, pois o app roda sem terminal e
não tem como digitar a senha. O comando valida a regra com `visudo` antes de
instalá-la:

```bash
cat > /tmp/ultimatevpngui.sudoers <<EOF
$USER ALL=(root) NOPASSWD: $(command -v openfortivpn || echo /usr/bin/openfortivpn), /usr/sbin/openvpn, /usr/bin/kill, /usr/bin/pkill
EOF
sudo visudo -cf /tmp/ultimatevpngui.sudoers \
  && sudo install -m 440 -o root -g root /tmp/ultimatevpngui.sudoers /etc/sudoers.d/ultimatevpngui
rm -f /tmp/ultimatevpngui.sudoers
```

> `kill` e `pkill` são usados para desconectar. Liberá-los sem senha permite
> encerrar qualquer processo como root; se preferir não fazer isso, veja a
> alternativa com `SUDO_ASKPASS` em [Privilégios](#privilégios-e-segurança).
> Se você compilou o `openfortivpn` em `/usr/local/bin`, o plugin usa esse
> binário: coloque esse caminho na regra.

**4. Instale o helper do IPsec (plugin FortiClient IPsec + SAML)**

```bash
sudo ./install/install-ipsec-helper.sh
```

O script:
- instala os pacotes do strongSwan que faltarem (`strongswan-swanctl`,
  `libcharon-extra-plugins` etc.);
- copia o helper e a biblioteca VICI (conferida por SHA256) para
  `/usr/local/libexec/ultimatevpngui/`, como root;
- cria `/etc/sudoers.d/ultimatevpngui-ipsec`, que libera sem senha só esse
  helper.

Rode-o de novo sempre que atualizar o projeto.

**5. (Opcional) Iniciar junto com a sessão**

```bash
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/ultimatevpngui.desktop <<EOF
[Desktop Entry]
Type=Application
Name=UltimateVPNGUI
Comment=Gerenciador de VPNs
Exec=$PWD/bin/ultimatevpngui.py
Icon=$PWD/icons/ultimatevpngui-connected.svg
X-GNOME-Autostart-enabled=true
EOF
```

## Uso

```bash
./bin/ultimatevpngui.py
```

O app fica na bandeja do sistema.

1. No menu do ícone, clique em **Abrir gerenciador**.
2. Em **Adicionar ▾**, escolha o tipo de VPN e preencha o formulário. Campos
   com `*` são obrigatórios.
3. Selecione a VPN e clique em **Conectar** (ou dê duplo clique). Nas VPNs
   com SAML, o navegador abre a página de login; a VPN fica como
   *Conectando…* até você concluir o login/MFA.
4. Acompanhe o andamento nas abas **Logs**, **Rotas** e **Conectividade**.

Também dá para conectar e desconectar direto pelo menu do ícone. Fechar a
janela só a esconde; para encerrar o app, use **Sair** (no menu do ícone ou
em Arquivo).

Atalhos: `Ctrl+F` busca, `F5` recarrega os perfis, `Ctrl+E` edita,
`Ctrl+D` copia, `Delete` exclui.

## Tipos de VPN e formato dos perfis

Cada VPN é um arquivo `<nome>.conf` em `~/.config/ultimatevpngui/profiles/`.
A chave `type` diz qual plugin cuida dele; as demais chaves são do plugin.
Os formulários geram esses arquivos, mas eles também podem ser editados à mão.

| Tipo | `type` | Observações |
|---|---|---|
| OpenVPN | `openvpn` | O resto do arquivo é o próprio `.ovpn`. Usuário/senha ficam em `<nome>.auth` (`0600`). Na importação, caminhos relativos (`ca`, `cert`, `key`...) viram absolutos. |
| FortiClient SSL | `openfortivpn` | `saml = 0`, com `username` e `password`. |
| FortiClient SSL + SAML | `openfortivpn` | `saml = 1` e `browser = <programa>`. Sem a chave `saml`, vale `1`. |
| FortiClient IPsec + SAML | `forti-ipsec` | Veja [a seção abaixo](#fortinet-ipsec--saml). |

Exemplo (FortiClient SSL):

```ini
type = openfortivpn
saml = 0
host = vpn.exemplo.com
port = 443
username = joao
password = ...
trusted-cert = <hash SHA256 do certificado do gateway>
set-dns = 0
set-routes = 1
test_ip = 10.0.0.1, 10.0.0.2
```

As chaves `type`, `saml`, `browser` e `test_ip` são só do app: o plugin as
remove antes de entregar o arquivo ao `openfortivpn`/`openvpn`.

**Teste de conectividade.** A aba Conectividade faz um ping (1 pacote,
timeout de 2 s) em cada IP de `test_ip`/`test_ips` (vários IPs separados por
vírgula ou em linhas repetidas). Serve para confirmar que o outro lado do
túnel responde.

**Diretórios extras de perfis.** Para usar perfis de outra pasta (por
exemplo, uma pasta sincronizada), liste os diretórios, um por linha, em
`~/.config/ultimatevpngui/profile_dirs`. Perfis criados pelo app vão sempre
para `~/.config/ultimatevpngui/profiles/`.

## Fortinet IPsec + SAML

O plugin `forti-ipsec` conecta a VPN IPsec/IKEv2 do FortiGate com chave
pré-compartilhada (PSK) e login SAML/SSO, sem o FortiClient. A tela de
cadastro segue a do FortiClient ("Editar a Conexão de VPN"): gateway(s), PSK,
SSO e, em *Configurações avançadas*, IKE, encapsulamento, propostas e grupos
DH das fases 1 e 2, tempos de chave, DPD, replay e PFS.

Valores padrão: IKEv2, AES128/AES256 com SHA256, DH 21 nas duas fases (PFS),
chave de 86400 s na fase 1 e 43200 s na fase 2, SAML na porta 9443 e
callback local na porta 8020.

**Redes remotas.** O FortiClient recebe do gateway as redes da VPN; o
strongSwan precisa que elas sejam informadas no perfil (em CIDR). Se o
gateway não aceitar alguma delas, ou se a rota não passar pelo IP virtual da
VPN, a conexão é encerrada. `0.0.0.0/0` não é aceito.

**Como conecta:**
1. Um processo em background, rodando como o seu usuário, faz a
   pré-autenticação SAML no gateway, abre o callback em
   `127.0.0.1:<porta de callback>` e abre o login no navegador. A URL de
   login não vai para o log.
2. Depois do login, o helper root carrega o túnel no strongSwan via VICI. A
   PSK e o token SAML chegam a ele por stdin, nunca pela linha de comando.
3. O helper confere se todas as redes foram aceitas e se as rotas usam o IP
   virtual. Só então a VPN aparece como conectada.

**Limitações:**
- Não suportados (aparecem desabilitados na tela): IKEv1, autenticação por
  certificado, DHCP sobre IPsec e IPsec sobre TCP.
- Sem SSO, usuário e senha são enviados via EAP. Isso é **experimental** e
  não foi testado contra um FortiGate.
- O túnel vive no daemon do strongSwan, não num processo: não há hora de
  início. As rotas são as da tabela 220 do strongSwan, que usa a interface
  física; o tráfego exibido é o da interface inteira.
- A PSK fica no arquivo do perfil (`0600`).

## Privilégios e segurança

Os clientes de VPN precisam de root, e o app roda sem terminal: um `sudo`
pedindo senha travaria em silêncio. Os plugins tentam, nesta ordem:

1. `sudo -n`, que funciona sem senha se houver uma regra `NOPASSWD` (passos
   3 e 4 da [instalação](#instalação));
2. `sudo -A`, se a variável `SUDO_ASKPASS` apontar para um programa gráfico
   de senha (ex.: `ssh-askpass`). Assim a senha é pedida a cada conexão, sem
   regra `NOPASSWD`.

Se nenhum dos dois funcionar, o plugin falha com uma mensagem explicando o
que configurar.

O helper do IPsec roda como root, então ele:
- fica instalado fora do diretório do usuário, como root (o usuário não
  consegue alterá-lo);
- valida de novo tudo o que recebe e só aceita algoritmos conhecidos;
- só cria e remove conexões e segredos com o prefixo `uvpn-`, sem mexer em
  outras VPNs IPsec da máquina.

Os perfis podem conter senhas e PSKs e são gravados com permissão `0600`.

## Logs e estado

Cada plugin guarda log e estado separados por perfil:

- Log: `~/.local/share/ultimatevpngui/<plugin>/<perfil>.log`
  (`$XDG_DATA_HOME`)
- PID e estado: `~/.local/state/ultimatevpngui/<plugin>/`
  (`$XDG_STATE_HOME`)

Os logs aparecem na aba **Logs** da janela.

## Arquitetura

```
bin/ultimatevpngui.py            launcher
ultimatevpngui/                  pacote Python
  app.py                         ponto de entrada
  tray.py                        ícone da bandeja (AppIndicator)
  gui.py                         janela principal (GTK 3)
  dialogs.py                     formulários OpenVPN / FortiClient SSL
  dialogs_ipsec.py               formulário IPsec no estilo do FortiClient
  kinds.py                       tipos de VPN: perfil <-> formulário
  ipsec.py                       modelo do perfil IPsec + autenticação SAML
  manager.py                     integra perfis, plugins e status (polling)
  profiles.py                    leitura/gravação dos perfis
  plugins.py                     descoberta e execução dos plugins
  sysinfo.py                     início do processo, interface e tráfego (/proc)
scripts/                         plugins (um executável por tipo de VPN)
  openfortivpn.sh
  openvpn.sh
  forti-ipsec.py
libexec/ipsec-vici-helper.py     helper root do IPsec (strongSwan/VICI)
install/install-ipsec-helper.sh  instala o helper e a regra do sudoers
vendor/                          biblioteca Python VICI (conferida por SHA256)
icons/                           ícones da bandeja
conf/                            modelos de perfil (editor de texto)
```

## Criando um plugin

Um plugin é qualquer executável em `scripts/` (shell, Python...). O nome do
arquivo sem extensão é o valor da chave `type` dos perfis (ex.:
`scripts/wireguard.sh` → `type = wireguard`). Ele recebe a ação e o caminho
do perfil:

```
<plugin> connect    <arquivo.conf>
<plugin> disconnect <arquivo.conf>
<plugin> status     <arquivo.conf>
<plugin> routes     <arquivo.conf>   (opcional)
```

- `connect`: inicia a VPN em background e retorna logo (código 0 se a
  tentativa começou).
- `disconnect`: encerra a conexão (código 0 se deu certo).
- `status`: imprime uma linha e sai com o código correspondente:

  | Saída | Código |
  |---|---|
  | `CONNECTED [<pid>]` | 0 |
  | `DISCONNECTED` | 1 |
  | `CONNECTING` | 2 |
  | erro | 3 |

- `routes` (opcional): imprime as rotas da VPN em texto livre e sai com 0.
  Quem não implementa sai com 3, como em qualquer ação desconhecida.

Para que o log apareça na janela, grave-o em
`~/.local/share/ultimatevpngui/<plugin>/<perfil>.log`.

Para adicionar um tipo novo:
1. Crie `scripts/<tipo>.sh` (use `scripts/openvpn.sh` como modelo) e rode
   `chmod +x` nele.
2. (Opcional) Crie `conf/template-<tipo>.conf` com um modelo de perfil.
3. Reinicie o app ou use **Arquivo → Recarregar perfis**. O tipo novo
   aparece em **Adicionar → Outro plugin (editor de texto)**.

## Créditos

- O fluxo SAML do FortiGate IPsec é baseado no
  [fortigate-saml-vpn](https://github.com/quincampoix/fortigate-saml-vpn),
  de Frédéric Martin (licença MIT).
- A biblioteca [vici](https://pypi.org/project/vici/) do strongSwan (licença
  MIT) é distribuída em `vendor/`.

## Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE).
