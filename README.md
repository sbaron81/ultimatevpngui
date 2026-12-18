# UltimateVPNGUI

Gerenciador de VPNs para Linux, com ícone na bandeja do sistema, que conecta
**várias VPNs ao mesmo tempo** e de **tipos diferentes**: OpenVPN,
FortiClient SSL, FortiClient SSL + SAML e FortiClient IPsec + SAML. Cada tipo
de VPN é um plugin (um script), então é fácil acrescentar outros.

![Janela principal](docs/screenshots/main-window.png)

## Recursos

- **Ícone na bandeja** com duas versões: escudo verde quando há alguma VPN
  conectada e cinza quando não há nenhuma. Clique esquerdo abre o
  gerenciador; clique direito abre o menu, que conecta e desconecta cada VPN.
- **Ao sair com VPNs conectadas**, o app pergunta se deve desconectá-las ou
  deixá-las rodando em segundo plano.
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
- **Sem root para quem usa sua conta:** os clientes de VPN rodam por helpers
  root que filtram a configuração, então um `.ovpn` ou perfil recebido de
  terceiros não consegue executar programas como root.

![Cadastro IPsec + SAML](docs/screenshots/ipsec-form.png)

## Pré-requisitos

- Linux com ambiente gráfico e suporte a ícones de bandeja (AppIndicator).
  No GNOME puro, instale a extensão *AppIndicator and KStatusNotifierItem
  Support* (o Ubuntu já vem com ela).
- Python 3.10 ou mais recente, com PyGObject (GTK 3), libnotify e, para o
  ícone na bandeja, XApp (Cinnamon, MATE, Xfce) ou AppIndicator/Ayatana
  (GNOME, KDE).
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

Escolha uma das formas abaixo. Em todas, use uma pasta de nome fixo: o
atalho do menu (passo 5) grava o caminho dela.

*Uma versão publicada (recomendado).* Veja a versão mais recente em
[Releases](https://github.com/sbaron81/ultimatevpngui/releases) e ajuste
`VERSAO`:

```bash
VERSAO=0.2.0
mkdir -p ~/.local/opt
curl -L "https://github.com/sbaron81/ultimatevpngui/archive/refs/tags/v${VERSAO}.tar.gz" \
  | tar -xz -C ~/.local/opt
mv ~/.local/opt/ultimatevpngui-${VERSAO} ~/.local/opt/ultimatevpngui
cd ~/.local/opt/ultimatevpngui
```

*Com git, numa versão publicada:*

```bash
git clone --branch v0.2.0 https://github.com/sbaron81/ultimatevpngui.git
cd ultimatevpngui
```

*Com git, na versão em desenvolvimento* (`main`, pode estar instável):

```bash
git clone https://github.com/sbaron81/ultimatevpngui.git
cd ultimatevpngui
```

**2. Instale as dependências do app**

```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-notify-0.7 \
                 gir1.2-ayatanaappindicator3-0.1 iproute2 procps
```

No Cinnamon, MATE ou Xfce, instale também a XApp. Com ela, o clique
esquerdo no ícone abre o gerenciador e o direito abre o menu (o Linux Mint
já vem com ela):

```bash
sudo apt install gir1.2-xapp-1.0
```

**3. Instale os clientes de VPN (plugins OpenVPN e FortiClient SSL)**

Instale só os que for usar:

```bash
sudo apt install openfortivpn openvpn
```

Não é preciso criar regra de `sudo` para eles: o app os inicia pelo helper
do passo 4.

**4. Instale os helpers root e a regra do sudoers**

```bash
sudo ./install/install-helpers.sh
```

O app roda sem terminal e não tem como digitar a senha do `sudo`. Por isso
os clientes de VPN são iniciados por dois helpers root pequenos, que o
script libera no `sudo` sem senha. Liberar o `openvpn` ou o `openfortivpn`
diretamente daria root a qualquer programa da sua conta (veja
[Privilégios](#privilégios-e-segurança)).

O script:
- instala os pacotes do strongSwan que faltarem (`strongswan-swanctl`,
  `libcharon-extra-plugins` etc.), usados pelo FortiClient IPsec + SAML;
- copia para `/usr/local/libexec/ultimatevpngui/`, como root:
  - `vpn-process-helper.py`, que inicia e encerra o `openvpn` e o
    `openfortivpn`;
  - `ipsec-vici-helper.py` e a biblioteca VICI (conferida por SHA256), que
    sobem os túneis IPsec;
- cria `/etc/sudoers.d/ultimatevpngui`, que libera sem senha **só esses dois
  helpers**;
- avisa se outra regra em `/etc/sudoers.d/` ainda libera `openvpn`,
  `openfortivpn`, `kill` ou `pkill`.

Rode-o de novo sempre que atualizar o projeto.

> Atualizando de uma versão anterior? O script substitui a regra antiga
> `/etc/sudoers.d/ultimatevpngui` (que liberava `openvpn`, `openfortivpn`,
> `kill` e `pkill` com qualquer argumento) e remove
> `/etc/sudoers.d/ultimatevpngui-ipsec`. Desconecte as VPNs antes de
> atualizar.

**5. Crie o atalho no menu de aplicativos**

```bash
./install/install-desktop.sh --autostart
```

Não usa `sudo`: cria o atalho **UltimateVPNGUI** no menu de aplicativos, só
para o seu usuário. Com `--autostart`, o app também inicia junto com a
sessão, só com o ícone na bandeja (sem abrir a janela). Sem essa opção, só
o atalho é criado. Para remover os dois, use
`./install/install-desktop.sh --uninstall`.

## Atualização

1. Desconecte as VPNs e feche o app (**Sair**, no menu do ícone).
2. Atualize os arquivos, do mesmo jeito que instalou:

   *Pelo arquivo da versão:* baixe a versão nova e substitua a pasta.

   ```bash
   VERSAO=0.2.0
   rm -rf ~/.local/opt/ultimatevpngui
   curl -L "https://github.com/sbaron81/ultimatevpngui/archive/refs/tags/v${VERSAO}.tar.gz" \
     | tar -xz -C ~/.local/opt
   mv ~/.local/opt/ultimatevpngui-${VERSAO} ~/.local/opt/ultimatevpngui
   cd ~/.local/opt/ultimatevpngui
   ```

   *Com git, numa versão publicada:*

   ```bash
   git fetch --tags
   git checkout v0.2.0
   ```

   *Com git, no `main`:* `git pull`
3. Rode os instaladores de novo. Os helpers root são uma cópia em
   `/usr/local/libexec/ultimatevpngui/` e **não se atualizam sozinhos**:

   ```bash
   sudo ./install/install-helpers.sh
   ./install/install-desktop.sh --autostart   # ou sem --autostart
   ```
4. Abra o app de novo pelo menu de aplicativos.

Seus perfis ficam em `~/.config/ultimatevpngui/`, fora da pasta do projeto, e
não são afetados pela atualização. Veja o que mudou em cada versão em
[Releases](https://github.com/sbaron81/ultimatevpngui/releases).

## Uso

Abra **UltimateVPNGUI** no menu de aplicativos (ou rode
`./bin/ultimatevpngui.py`). O gerenciador abre e o app fica na bandeja do
sistema. Abrir o app de novo não cria outro ícone: só traz a janela de volta.

**Ícone na bandeja.** O comportamento depende do ambiente gráfico:

| Ambiente | Clique esquerdo | Clique direito |
|---|---|---|
| Cinnamon, MATE, Xfce (com XApp) | abre o gerenciador | menu |
| GNOME (extensão AppIndicator), KDE | menu | menu |

No GNOME e no KDE o ícone usa o AppIndicator, cujo protocolo não avisa o app
sobre cliques: qualquer clique abre o menu. Nesse caso, use **Abrir
gerenciador**, o primeiro item do menu, ou o **clique do meio** no ícone.
Para forçar um modo, defina `ULTIMATEVPNGUI_TRAY=xapp` ou
`ULTIMATEVPNGUI_TRAY=appindicator`.

1. Abra o gerenciador.
2. Em **Adicionar ▾**, escolha o tipo de VPN e preencha o formulário. Campos
   com `*` são obrigatórios.
3. Selecione a VPN e clique em **Conectar** (ou dê duplo clique). Nas VPNs
   com SAML, o navegador abre a página de login; a VPN fica como
   *Conectando…* até você concluir o login/MFA.
4. Acompanhe o andamento nas abas **Logs**, **Rotas** e **Conectividade**.

Também dá para conectar e desconectar direto pelo menu do ícone. Fechar a
janela só a esconde; para encerrar o app, use **Sair** (no menu do ícone ou
em Arquivo). Se houver VPNs conectadas, o app pergunta:
- **Desconectar e sair:** encerra as VPNs e depois o app;
- **Manter conectadas e sair:** as VPNs continuam rodando em segundo plano.
  Ao abrir o app de novo, ele mostra as que continuam conectadas;
- **Cancelar:** o app continua aberto.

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

**O que o helper aceita.** Antes de iniciar o cliente, o helper root filtra a
configuração por uma lista de permissões:
- **OpenVPN:** as diretivas usuais de cliente (`remote`, `ca`, `cert`,
  `key`, `tls-auth`, `auth-user-pass`, `route`, `redirect-gateway`,
  `data-ciphers`...) e os blocos embutidos (`<ca>`, `<key>`, ...). São
  recusadas as que executam programas, carregam bibliotecas ou gravam
  arquivos: `up`, `down`, `route-up`, `script-security`, `plugin`,
  `management`, `log`, `status`, `config`, entre outras.
- **openfortivpn:** as chaves conhecidas (`host`, `port`, `username`,
  `password`, `trusted-cert`, `realm`, `set-routes`...). São recusadas
  `pppd-plugin`, `pppd-log`, `pppd-call` e `pppd-ipparam`.
- Diretivas desconhecidas também são recusadas, com uma mensagem no log
  indicando qual foi.
- Os arquivos citados (`ca`, `cert`, `key`, `auth-user-pass`, `ca-file`...)
  precisam de caminho absoluto e são lidos **com as suas permissões**: o
  perfil não consegue fazer o root ler um arquivo que você não poderia ler.

**Navegador.** A chave `browser` aceita só navegadores conhecidos
(`xdg-open`, `firefox`, `google-chrome`, `chromium`, `brave-browser`,
`microsoft-edge`, `opera`, `vivaldi` e variantes). Outro valor vira
`xdg-open`.

**Teste de conectividade.** A aba Conectividade faz um ping (1 pacote,
timeout de 2 s) em cada IP de `test_ip`/`test_ips` (vários IPs separados por
vírgula ou em linhas repetidas). Serve para confirmar que o outro lado do
túnel responde.

**Diretórios extras de perfis.** Para usar perfis de outra pasta, liste os
diretórios, um por linha, em `~/.config/ultimatevpngui/profile_dirs`. Perfis
criados pelo app vão sempre para `~/.config/ultimatevpngui/profiles/`.

> Os perfis podem conter senhas e PSKs em texto puro. Evite apontar para
> pastas sincronizadas com a nuvem (Google Drive, Dropbox, OneDrive...): lá
> as permissões `0600` não valem e o arquivo fica copiado no provedor.

## Fortinet IPsec + SAML

O plugin `forti-ipsec` conecta a VPN IPsec/IKEv2 do FortiGate com chave
pré-compartilhada (PSK) e login SAML/SSO, sem o FortiClient. A tela de
cadastro segue a do FortiClient ("Editar a Conexão de VPN"): gateway(s), PSK,
SSO e, em *Configurações avançadas*, IKE, encapsulamento, propostas e grupos
DH das fases 1 e 2, tempos de chave, DPD, replay e PFS.

Valores padrão: IKEv2, AES128/AES256 com SHA256, DH 21 nas duas fases (PFS),
chave de 86400 s na fase 1 e 43200 s na fase 2, SAML na porta 9443 e
callback local na porta 8020. Algoritmos considerados quebrados (3DES, MD5,
DH 1 e 2) não são oferecidos.

**Redes remotas.** O FortiClient recebe do gateway as redes da VPN; o
strongSwan precisa que elas sejam informadas no perfil (em CIDR). Se o
gateway não aceitar alguma delas, ou se a rota não passar pelo IP virtual da
VPN, a conexão é encerrada. Por segurança, só são aceitas redes com prefixo
`/8` ou maior, fora de loopback, link-local e multicast: redes amplas como
`0.0.0.0/1` mandariam todo o tráfego para o gateway.

**Como conecta:**
1. Um processo em background, rodando como o seu usuário, faz a
   pré-autenticação SAML no gateway, abre o callback em
   `127.0.0.1:<porta de callback>` e abre o login no navegador. A porta é
   ocupada antes de abrir o navegador: se outro programa já a estiver
   usando, a conexão falha em vez de entregar o token a ele. A URL de login
   não vai para o log.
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

Os clientes de VPN precisam de root, e o app roda sem terminal. Por isso o
app nunca chama `openvpn`, `openfortivpn` ou `kill` com `sudo` diretamente:
liberar esses programas sem senha daria root a qualquer processo da sua
conta (por exemplo, `openvpn --up /bin/sh` ou `pppd-plugin`). Em vez disso,
os plugins chamam dois helpers root:

| Helper | Usado por | Faz |
|---|---|---|
| `vpn-process-helper.py` | OpenVPN, FortiClient SSL, FortiClient SSL + SAML | Filtra a configuração, inicia o cliente e o encerra |
| `ipsec-vici-helper.py` | FortiClient IPsec + SAML | Carrega e remove o túnel no strongSwan via VICI |

Os dois:
- ficam em `/usr/local/libexec/ultimatevpngui/`, como root (o usuário não
  consegue alterá-los), e não importam nada do diretório do projeto;
- validam tudo o que recebem; segredos (PSK, token SAML, configuração)
  chegam por stdin, nunca pela linha de comando;
- só mexem no que pertence a quem chamou o `sudo` (`SUDO_UID`): um usuário
  não encerra as VPNs de outro.

Além disso, o `vpn-process-helper.py`:
- usa só os binários do sistema (`/usr/sbin/openvpn`,
  `/usr/bin/openfortivpn` ou as versões em `/usr/local`), que precisam
  pertencer ao root;
- grava a configuração filtrada e as cópias dos certificados em
  `/run/ultimatevpngui/<uid>/`, legíveis só pelo root, e as apaga ao
  desconectar;
- abre o log com as permissões do usuário, então um link simbólico no lugar
  do log não faz o root gravar em arquivos do sistema;
- antes de encerrar um cliente, confere que o PID ainda é aquele cliente
  (executável e linha de comando), para não matar outro processo que tenha
  herdado o mesmo PID.

O `ipsec-vici-helper.py` só cria e remove conexões e segredos com o prefixo
`uvpn-<uid>-`, sem mexer em outras VPNs IPsec da máquina.

**Sem regra `NOPASSWD`.** Se preferir digitar a senha a cada conexão, não
instale a regra do sudoers e defina `SUDO_ASKPASS` com um programa gráfico de
senha (ex.: `ssh-askpass`). Os plugins usam `sudo -A` nesse caso, ainda
chamando só os helpers.

Os perfis podem conter senhas e PSKs e são gravados com permissão `0600`.

## Logs e estado

Cada plugin guarda log e estado separados por perfil:

- Log: `~/.local/share/ultimatevpngui/<plugin>/<perfil>.log`
  (`$XDG_DATA_HOME`)
- Estado do IPsec: `~/.local/state/ultimatevpngui/forti-ipsec/`
  (`$XDG_STATE_HOME`)
- PID e configuração filtrada do OpenVPN/openfortivpn:
  `/run/ultimatevpngui/<uid>/` (do root; apagados ao desconectar)

Os logs aparecem na aba **Logs** da janela.

## Arquitetura

```
bin/ultimatevpngui.py            launcher
ultimatevpngui/                  pacote Python
  app.py                         ponto de entrada (instância única; --tray)
  tray.py                        ícone da bandeja (XApp ou AppIndicator)
  gui.py                         janela principal (GTK 3)
  dialogs.py                     formulários OpenVPN / FortiClient SSL
  browsers.py                    navegadores permitidos para o login SAML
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
libexec/vpn-process-helper.py    helper root do openvpn/openfortivpn
libexec/ipsec-vici-helper.py     helper root do IPsec (strongSwan/VICI)
install/install-helpers.sh       instala os helpers e a regra do sudoers
install/install-desktop.sh       atalho no menu de aplicativos e autostart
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
3. Se o cliente da VPN precisar de root, **não** libere o binário dele no
   sudoers: crie um helper em `libexec/` que valide a configuração, como o
   `vpn-process-helper.py`, e libere só o helper.
4. Reinicie o app ou use **Arquivo → Recarregar perfis**. O tipo novo
   aparece em **Adicionar → Outro plugin (editor de texto)**.

## Créditos

- O fluxo SAML do FortiGate IPsec é baseado no
  [fortigate-saml-vpn](https://github.com/quincampoix/fortigate-saml-vpn),
  de Frédéric Martin (licença MIT).
- A biblioteca [vici](https://pypi.org/project/vici/) do strongSwan (licença
  MIT) é distribuída em `vendor/`.

## Licença

Distribuído sob a licença MIT. Veja [LICENSE](LICENSE).
