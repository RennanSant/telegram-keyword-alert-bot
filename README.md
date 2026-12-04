# Telegram Monitor

Monitora os grupos e canais do Telegram em que a sua conta já está e **avisa no celular** quando uma mensagem contém palavras-chave que você cadastrou.

**Objetivo principal:** acompanhar grupos de promoção (ex.: "ps5", "monitor samsung", "s25 ultra") e ser avisado na hora em que a oferta aparece.

**Outros usos:** serve para qualquer grupo em que você queira ser alertado por assunto: vagas de emprego, avisos de condomínio, alertas de sistemas, notícias, cotações. Basta trocar as palavras-chave.

Roda 24/7 em Docker, em qualquer servidor ou máquina com Docker. Foi testado em um Raspberry Pi com pouca memória e funcionou bem (~55 MB de RAM).

---

## Sumário
1. [Como funciona](#como-funciona)
2. [Palavras-chave e comandos](#palavras-chave-e-comandos)
3. [Tutorial de configuração](#tutorial-de-configuração)
4. [Configurações avançadas](#configurações-avançadas)
5. [Operação](#operação)
6. [Cuidados](#cuidados)

---

## Como funciona

```
Mensagem nova em um grupo/canal seu
        │
        ▼
 main.py   handler()        recebe o evento do Telegram (Telethon, sua conta pessoal)
   · ignora conversas privadas, mensagens vazias e as do próprio bot
        │
        ▼
 matcher.py  find_matches() normaliza (minúsculas, sem acento) e procura as palavras-chave
   · sem match → descarta, nada é gravado
        │
        ▼
 main.py
   · mesma mensagem na última 1 h? → descarta (anti-duplicata)
   · passou do limite de alertas por hora? → descarta e avisa uma vez
   · coloca o alerta na fila (máx. 50)
        │
        ▼
 main.py  worker()          tira da fila, um por vez
        │
        ▼
 notifier.py  send_alert()  formata, respeita o intervalo mínimo e envia pelo bot
        │
        ▼
 Chat com o seu bot  →  notificação no celular
```

Duas identidades diferentes:

| Quem | Credencial | Faz o quê |
|---|---|---|
| **Sua conta pessoal** | `api_id` + `api_hash` + arquivo `.session` | Lê os grupos e vê os comandos que você digita |
| **O bot** | `BOT_TOKEN` | Só envia os alertas e as respostas dos comandos |

O bot **não recebe** mensagens de ninguém. Os comandos funcionam porque o monitor, logado como você, vê o que você escreve no chat com o bot. Por isso só a sua conta consegue alterar a lista de palavras.

### Exemplo de alerta
```
🔔 Grupo de Ofertas Tech
🔎 ps5
┃ Console PlayStation 5 Slim 1TB
┃ De R$ 4.299 por R$ 3.599 à vista
🔗 Abrir mensagem
```

---

## Palavras-chave e comandos

**Cada destino dos alertas é um monitor com a sua própria lista de palavras-chave** (veja [Destinos dos alertas](#destinos-dos-alertas)). Os comandos de palavras-chave valem para o chat em que você os digita: no chat privado com o bot, mexem na lista do chat privado; dentro de um grupo de destino com comandos ligados, mexem na lista daquele grupo.

As listas ficam em `data/destinations.json`.

| Comando | O que faz | Onde |
|---|---|---|
| `/list` | Mostra as palavras-chave deste chat | privado e grupos com comandos |
| `/add ps5, xbox` | Adiciona (separe por vírgula) | privado e grupos com comandos |
| `/remove ps5` ou `/remove 2` | Remove pelo nome ou pelo número da lista | privado e grupos com comandos |
| `/destinos` | Lista os destinos | só no privado |
| `/destino add Nome do Grupo` | Cadastra um grupo como destino (o bot precisa estar nele) | só no privado |
| `/destino on 2` / `/destino off 2` | Liga ou desliga o destino de número 2 | só no privado |
| `/destino cmd 2 on` / `off` | Aceita (ou não) comandos digitados dentro do grupo 2 | só no privado |
| `/destino rm 2` | Remove o destino de número 2 | só no privado |
| `/health` | Mostra se o aviso diário de funcionamento está ligado |
| `/health on` / `/health off` | Liga ou desliga o aviso diário de funcionamento |
| `/help` | Ajuda |

Maiúsculas e acentos não importam. Como cada tipo de termo casa:

| Termo | Regra | Exemplo |
|---|---|---|
| `ps5` (uma palavra) | Palavra inteira | casa "Console PS5", não casa "PS50" |
| `monitor samsung` (várias) | Todas as palavras **por perto**, em qualquer ordem | casa "Monitor Gamer Samsung" e "Samsung Odyssey Monitor" |
| `"playstation 5"` (entre aspas) | Trecho exato, na ordem digitada | não casa "PlayStation Plus: 5 jogos" |

"Por perto" = até `MATCH_PROXIMITY_WORDS` palavras extras entre as do termo (padrão 2).
Quanto mais genérica a palavra (`ps5`, `samsung`), mais alertas; termos específicos reduzem o ruído.

> Alterações feitas pelo bot valem na hora. Se editar o `data/destinations.json` à mão, reinicie o container.
>
> O `keywords.txt` é só a **lista inicial**: na primeira execução ela vira a lista do chat privado. Depois disso, o arquivo vivo é o `data/destinations.json`.

---

## Destinos dos alertas

Por padrão os alertas vão para o seu chat privado com o bot. Você pode mandá-los **também (ou só) para grupos**, e ligar, desligar, trocar ou remover cada destino pelo bot, sem mexer em código nem reiniciar.

**Cada destino é um monitor independente**, com:
- **palavras-chave próprias:** o chat privado pode acompanhar `ps5` e `monitor samsung` enquanto o grupo acompanha só `s25`. Uma mensagem que case com os dois vai para os dois, cada um mostrando as palavras que casaram na sua lista;
- **comandos próprios** (opcional): um grupo pode aceitar `/list`, `/add` e `/remove` digitados dentro dele, para gerenciar as palavras daquele grupo.

```
/destinos
Destinos dos alertas:
1. Meu chat privado — ✅ ligado · 6 palavras
2. Meu Grupo de Ofertas — ✅ ligado · 6 palavras · comandos no grupo: desligados
```

**Para adicionar um grupo:**
1. No Telegram, abra o grupo e adicione o seu bot como membro (não precisa ser administrador em grupos comuns).
2. No chat com o bot, envie `/destino add Meu Grupo de Ofertas` (o nome do grupo, sem se preocupar com maiúsculas ou acentos).
3. O monitor procura o grupo entre as suas conversas, **envia uma mensagem de teste** para provar que o bot consegue escrever lá e só então cadastra. Se der erro, nada é cadastrado e o bot explica o motivo.

O grupo novo começa com uma **cópia** das palavras-chave do chat privado; a partir daí as listas são independentes.

**Para gerenciar as palavras de dentro do grupo:**
1. No chat privado com o bot: `/destino cmd 2 on` (padrão: desligado).
2. Dentro do grupo, digite `/add playstation`, `/list` ou `/remove 1`. O bot responde no próprio grupo.

Só vale o que **você** digita, com a sua conta; ninguém mais do grupo consegue usar os comandos. O que você digitar no grupo, e as respostas do bot, ficam visíveis para os membros. Comandos de gestão (`/destinos`, `/destino ...`, `/health`) só funcionam no chat privado; no grupo o bot responde que eles são só do privado. Qualquer outro comando é ignorado (pode ser de outro bot do grupo).

**Para trocar de grupo:** `/destino off 2` no antigo e `/destino add Novo Grupo`, ou `/destino rm 2`.

Regras de funcionamento:
- **Destinos nunca são monitorados**, mesmo desligados. Assim, uma mensagem de outra pessoa no grupo de destino com uma palavra-chave não gera um alerta de volta no mesmo grupo. Se você remover o destino (`rm`), o grupo volta a ser monitorado normalmente.
- **Cada destino tem o seu próprio limite de envio e o seu teto de alertas por hora** (veja "Proteções contra bloqueio"), e a falha de um não afeta os outros.
- **O antiduplicata é por destino:** a mesma mensagem não alerta o mesmo destino duas vezes na mesma hora.
- **Falha permanente desativa o destino sozinho.** Se o bot for removido do grupo ou o grupo for apagado, o destino é desligado e o bot avisa no seu chat privado. Erros passageiros (rede, limite do Telegram) só ficam no log.
- **O chat privado é o canal de controle**: respostas de comandos e avisos (limite por hora, aviso diário, destino desativado) sempre chegam nele. Ele pode ser desligado (`/destino off 1`) para não receber alertas, mas não pode ser removido.
- Quem está no grupo vê os alertas (nome do grupo de origem e texto da oferta).
- Se um grupo comum for convertido em supergrupo, o Id dele muda e o envio falha; refaça o cadastro com `/destino add`.

---

## Tutorial de configuração

### Requisitos
- Uma conta do Telegram (o app instalado no celular, para receber o código de login).
- **Python 3.10+** na máquina onde você fará o login (uma única vez).
- **Docker** e **Docker Compose** no servidor onde o monitor vai rodar.

### Passo 1 — Obter `API_ID` e `API_HASH`
Esses dois valores identificam o seu *aplicativo* junto ao Telegram.
1. Acesse https://my.telegram.org e entre com o seu número de telefone (o Telegram envia um código ao app).
2. Clique em **API development tools**.
3. Preencha o formulário: *App title* e *Short name* podem ser qualquer nome (ex.: "monitor"). *Platform*: Other.
4. Anote o **App api_id** (um número) e o **App api_hash** (texto de 32 caracteres).

> Eles ficam ligados à sua conta. Não compartilhe.

### Passo 2 — Criar o bot e obter o `BOT_TOKEN`
O bot é quem manda os alertas para você.
1. No Telegram, procure por **@BotFather** (o oficial, com selo azul) e inicie a conversa.
2. Envie `/newbot`.
3. Escolha um **nome** (aparece na conversa) e um **username** que termine em `bot` (ex.: `meu_monitor_bot`).
4. O BotFather responde com o **token**, no formato `123456789:AAAA...`. Anote.
5. Abra o seu bot novo (link na resposta do BotFather) e envie `/start`. **Sem isso o bot não consegue te escrever.**

> Se o token vazar, envie `/revoke` ao @BotFather, escolha o bot e use o token novo.

### Passo 3 — Preparar o projeto e o `.env`
Na pasta do projeto, crie o ambiente Python e o arquivo de configuração.

A pasta `.venv` é um *ambiente virtual*: uma cópia isolada do Python com as bibliotecas do projeto (parecido com o `node_modules` do Node). Ela só é necessária na máquina onde você faz o login (Passos 4 e 5); o container Docker traz as próprias bibliotecas, então a `.venv` **não** vai para o servidor.

**Windows (PowerShell):**
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```
**Linux / macOS:**
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Abra o `.env` e preencha (sem aspas nem espaços):
```
API_ID=123456
API_HASH=0123456789abcdef0123456789abcdef
BOT_TOKEN=123456789:AAAA...
ALERT_CHAT_ID=
SESSION_PATH=./data/monitor
```
Deixe `ALERT_CHAT_ID` em branco por enquanto: você só descobre esse valor no Passo 5.

### Passo 4 — Login e geração do `.session`
O arquivo `.session` é o "cookie de login" da sua conta. Com ele o monitor entra no Telegram **sem pedir código toda vez**. É criado pelo `app/login.py`, uma única vez.

1. Com o ambiente ativado, rode:
   ```
   python app/login.py        # no Windows: python app\login.py
   ```
2. Informe, quando pedir:
   - **Telefone** com código do país (ex.: `+5511999999999`);
   - **Código** que chega no app do Telegram, na conversa "Telegram" (não é SMS);
   - **Senha de duas etapas**, só se você a tiver ativado.
3. Ao final aparece `Logado como: <seu nome>` e o arquivo `data/monitor.session` é criado.

> O `.session` dá acesso total à sua conta. Trate como senha: nunca comite, nunca envie a ninguém. Se precisar invalidá-lo, encerre o dispositivo em Telegram → Configurações → Dispositivos.

### Passo 5 — Descobrir o seu Id (`ALERT_CHAT_ID`)
É o número da sua conta; os alertas serão enviados para ele.
```
python app/whoami.py       # no Windows: python app\whoami.py
```
Aparece `Seu Id (ALERT_CHAT_ID): 123456789`. Coloque esse número no `.env`.

(Alternativa: conversar com o bot **@userinfobot**, que responde com o seu Id.)

### Passo 6 — Palavras-chave iniciais
Edite o `keywords.txt` (uma palavra ou expressão por linha). É só a lista inicial do chat privado, usada na primeira execução: depois você gerencia tudo pelo bot com `/add`, `/remove` e `/list`.
```
ps5
monitor samsung
"playstation 5"
```

### Passo 7 — Deploy no servidor
O servidor precisa de Docker e Docker Compose. Copie para ele a pasta do projeto, **sem a `.venv`**, mas **com** a pasta `data/` (que contém o `.session`) e o `.env`:
```
scp -r app data Dockerfile docker-compose.yml requirements.txt keywords.txt .env  usuario@servidor:~/telegram-monitor/
```
(Também dá para rodar os passos 3 a 5 direto no servidor, se ele tiver Python.)

No servidor, dentro da pasta:
```
cd ~/telegram-monitor
sudo chown -R 10001 data          # o container roda como usuário 10001
sudo docker compose up -d --build
```

### Passo 8 — Verificar e testar
```
sudo docker logs telegram-monitor
```
Deve aparecer algo como:
```
Monitorando com 3 palavras-chave | NOTIFY_BOT=True FORWARD_TO_SAVED=False | aviso diário=True às 09h
```
Depois, no Telegram, abra o chat com o seu bot e envie `/list`. Se ele responder com as palavras, está tudo funcionando. Quando uma mensagem com uma palavra-chave aparecer em algum grupo seu, o alerta chega nesse mesmo chat.

Cerca de 1 minuto após subir, `sudo docker ps` deve mostrar o container como `(healthy)`.

O container usa `restart: unless-stopped`: volta sozinho após queda de energia ou de internet.

---

## Monitoramento de saúde

Dois mecanismos independentes avisam se o monitor parou de funcionar:

**1. Aviso diário no Telegram.** Todo dia, no horário configurado (padrão 9h), o bot manda:
```
✅ Monitor ativo
• Destinos ligados:
   – Meu chat privado: 5 palavras-chave
   – Meu Grupo de Ofertas: 3 palavras-chave
• 12 alertas nas últimas 24h
• ligado há 3d 4h
```
Se a mensagem de um dia não chegar, algo parou (monitor fora do ar, sessão invalidada, servidor desligado). Para desligar o aviso, envie `/health off` ao bot; `/health on` religa. A escolha fica salva e sobrevive a reinícios.

**2. Healthcheck do Docker.** O app grava um "pulso" a cada 30 s enquanto estiver conectado ao Telegram. O Docker confere esse pulso a cada minuto e marca o container como `unhealthy` se ele tiver mais de 2 minutos (veja com `sudo docker ps`). Além disso, se o monitor ficar mais de 5 minutos sem conexão, ele encerra o próprio processo e o Docker o reinicia automaticamente.

O `unhealthy` por si só não reinicia o container; quem reinicia é o encerramento do processo acima.

---

## Configurações avançadas

### Arquivos
```
├── app/
│   ├── main.py        # conexão, filtros, fila, comandos do bot
│   ├── matcher.py     # normalização e regras de casamento
│   ├── notifier.py    # formatação, envio pelo bot, limite de envio
│   ├── destinations.py # lista de destinos dos alertas (chat privado, grupos)
│   ├── health.py      # aviso diário: horário, uptime, configurações salvas
│   ├── login.py       # login único (cria o .session)
│   └── whoami.py      # mostra o seu Id numérico
├── data/              # .session, keywords.txt, settings.json e destinations.json (SEGREDO)
├── keywords.txt       # lista inicial (copiada para data/ na 1ª execução)
├── .env               # credenciais (SEGREDO, fora do git)
├── .env.example       # modelo do .env
├── Dockerfile
├── docker-compose.yml
└── requirements.txt   # telethon, python-dotenv, httpx
```

### Variáveis do `docker-compose.yml`
| Variável | Padrão | Função |
|---|---|---|
| `NOTIFY_BOT` | `true` | Alerta pelo bot a cada match |
| `FORWARD_TO_SAVED` | `false` | Encaminha a mensagem original para as "Mensagens Salvas" (não gera notificação no celular) |
| `MATCH_PROXIMITY_WORDS` | `2` | Palavras extras permitidas entre as de um termo |
| `KEYWORDS_PATH` | `/data/keywords.txt` | Onde fica a lista editável pelo bot |
| `HEALTH_HOUR` | `9` | Hora do aviso diário de funcionamento (0–23) |
| `TIMEZONE` | `America/Sao_Paulo` | Fuso usado para a hora acima |
| `HEARTBEAT_PATH` | `/tmp/heartbeat` | Arquivo de "pulso" consultado pelo healthcheck (não precisa mexer) |
| `MAX_ALERTS_PER_HOUR` | `60` (no código) | Teto de alertas por hora, por destino (proteção contra loops) |
| `MIN_GAP_SECONDS` | `3` (no código) | Intervalo mínimo entre mensagens do bot no chat privado (máx. 20/min) |
| `MIN_GAP_GROUP_SECONDS` | `4` (no código) | Intervalo mínimo entre mensagens do bot em cada grupo (máx. 15/min; o Telegram aceita 20) |

Com `NOTIFY_BOT` e `FORWARD_TO_SAVED` em `false`, o monitor só registra os matches no log. Os comandos do bot continuam funcionando.

### Proteções contra bloqueio do bot
- Intervalo mínimo entre envios **por chat**: 3 s no privado e 4 s em cada grupo. Os destinos são atendidos em paralelo, então ter mais de um não deixa o alerta mais lento.
- Fila de até 50 alertas; o excedente é descartado.
- Teto de 60 alertas por hora, com aviso único quando atingido.
- Resposta `429` do Telegram: espera o tempo pedido e tenta de novo (até 3 vezes).

---

## Operação

Todos os comandos abaixo rodam no servidor, na pasta do projeto.

| Tarefa | Comando |
|---|---|
| Ver logs | `sudo docker logs -f telegram-monitor` |
| Aplicar mudança no compose | `sudo docker compose up -d` (**`restart` não relê o compose**) |
| Aplicar mudança no código | copiar os arquivos e `sudo docker compose up -d --build` |
| Reiniciar | `sudo docker compose restart` |
| Parar | `sudo docker compose stop` |
| Memória em uso | `sudo docker stats telegram-monitor --no-stream` |
| Estado de saúde | `sudo docker ps` (coluna STATUS: `healthy` / `unhealthy`) |

---

## Cuidados

- **`.session` e `.env` são segredos.** Quem tem o `.session` acessa a sua conta do Telegram; quem tem o `BOT_TOKEN` envia mensagens como o bot. Nunca comite nem envie a ninguém (o `.gitignore` já protege). Se o token vazar: `/revoke` no @BotFather e atualize o `.env`.
- **Nunca use a mesma sessão em dois lugares ao mesmo tempo.** Rodar o monitor no seu computador enquanto o container está ligado no servidor pode invalidar a sessão (`AuthKeyDuplicated`). Para usar a sessão em outro lugar, pare o container antes: `sudo docker compose stop`.
- **Use a conta de forma passiva.** O monitor só lê. Não envie mensagens automáticas em grupos com a conta pessoal.
- **O token não deve aparecer em logs.** A URL da API contém o token, então o log da biblioteca `httpx` fica em `WARNING` e os erros de envio do bot são registrados sem a URL.
- **Anti-loop:** os alertas do bot chegam na sua conta como mensagens recebidas. O monitor ignora o bot (pelo Id no começo do token) e as conversas privadas; sem isso ele casaria com o próprio alerta e geraria alertas infinitos.
- **Sessão caiu** (por exemplo, ao encerrar o dispositivo nas configurações do Telegram): rode o `login.py` de novo e copie o novo `data/monitor.session` para o servidor.
- **Conversas privadas** (pessoas e bots) ficam fora do monitoramento. Grupos e canais são monitorados.
- **Só você controla o bot.** Os comandos só valem quando vêm da sua conta, inclusive nos grupos com comandos ligados, e o bot não responde a outras pessoas. Quem está em um grupo de destino apenas **recebe** os alertas.

## Segurança do repositório (guardrail)

Este projeto lida com credenciais de uma conta pessoal, então o repositório traz uma proteção contra vazamento acidental. Depois de clonar, ative os hooks **uma vez**:

```
git config core.hooksPath .githooks
```

A partir daí, o `scripts/guardrail.py` (Python puro, sem dependências) roda automaticamente:

| Momento | Hook | O que verifica |
|---|---|---|
| `git commit` | `pre-commit` | tudo o que está no stage |
| `git commit` | `commit-msg` | mensagem e identidade do autor |
| `git push` | `pre-push` | **todo o histórico** de todas as branches (pega segredo mesmo que tenha sido apagado em um commit posterior) |

Ele bloqueia:
- **Arquivos proibidos:** `.env`, a pasta `data/` (sessão, destinos e configurações), `*.session`, chaves e certificados, backups, logs e binários (imagens podem conter dados pessoais).
- **Padrões de segredo:** token de bot, tokens do GitHub, chaves da AWS e do Slack, chaves privadas, `api_hash`, `API_ID` preenchido, senhas em texto, telefones, e-mails, IPs de rede interna, convites do Telegram e caminhos de usuário.
- **Os seus valores reais:** o scanner lê o seu `.env` e o `data/destinations.json` (que nunca vão para o git) e bloqueia qualquer arquivo que contenha esses valores. Para proteger termos extras, liste-os, um por linha, em um arquivo `.guardrail-local` (também ignorado pelo git).

O scanner **nunca imprime o valor encontrado**, só o arquivo, a linha e a regra. Para um falso positivo pontual, coloque o comentário `guardrail:allow` na linha. Para varrer tudo manualmente: `python scripts/guardrail.py --tree`.

Os hooks podem ser pulados com `--no-verify`; por isso, ative também o **secret scanning** e o **push protection** do GitHub no repositório.

## Licença

Distribuído sob a licença **GNU GPL v3.0**. Veja o arquivo [LICENSE](LICENSE). Quem reutilizar ou adaptar este código precisa manter as suas versões também abertas sob a mesma licença.

## Ideias futuras
- Juntar ofertas parecidas de canais diferentes (hoje cada canal gera um alerta).
- Permitir que outras pessoas escolhidas usem os comandos no grupo (hoje só você).
