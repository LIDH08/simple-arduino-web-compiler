# simple-arduino-web-compiler

🇬🇧 [Read in English](README.md) · Projeto irmão: [simple-openscad-web-slicer](https://github.com/LIDH08/simple-openscad-web-slicer)

Interface web (pensada para o telemóvel) para colar código Arduino, compilar com o `arduino-cli`
e descarregar o `.bin` / `.hex`. Corre em Docker, num servidor da tua rede (ex.: ao lado do Frigate ou do Home Assistant).

> 📱 **Este projeto foi criado para compilar código Arduino pela Web a partir de um smartphone.** No
> telemóvel colas o código ou envias o zip do projeto, o servidor compila e tu descarregas o `.bin`.
> Não precisas de computador para nada disto.

> ⚠️ **Usa por tua conta e risco.** É um projeto pessoal e não tem garantia. Testa sempre o firmware
> antes de o usares em equipamento real e nunca exponhas o servidor à internet.

> Feito com a ajuda do [Claude](https://claude.ai) (Anthropic), que escreveu a maior parte do código a partir dos meus requisitos e testes.

## Instalação

```bash
git clone https://github.com/LIDH08/simple-arduino-web-compiler.git /opt/simple-arduino-web-compiler
cd /opt/simple-arduino-web-compiler
nano docker-compose.yml          # muda APP_PASSWORD (e a porta, se a 8095 estiver ocupada)
docker compose up -d --build
docker compose logs -f           # 1.º arranque: instala o core ESP32 (vários minutos, ~1-2 GB)
```

Quando aparecer `Arduino Web pronto`, abre no telemóvel: `http://IP-DO-SERVIDOR:8095`.
No Chrome Android: ⋮ → **Adicionar ao ecrã principal**, para ficar como uma app.

## Utilização no telemóvel

1. **Placa** → procura (ex.: `s3`) → escolhe a placa e as opções (PSRAM, Flash, Partition Scheme…) → **Guardar placa**.
   Cada projeto guarda a sua placa; um projeto novo herda a placa do projeto atual.
2. **Código** → **📋 Colar** → mantém o dedo na caixa → Colar → **Substituir e compilar**.
3. **Resultado** → vês a compilação; se houver erro, toca na linha sublinhada para saltar para ela no código.
4. Descarrega o ficheiro:
   - `projeto.ino.bin` → aplicação (é este que se usa em OTA / páginas de update do ESP)
   - `projeto.ino.merged.bin` → imagem completa (bootloader + partições + app), gravar no endereço `0x0`
   - `projeto.ino.hex` → placas AVR (Uno, Nano…)

Projetos com vários ficheiros: botão **＋** ao lado da lista de ficheiros (`config.h`, `display.cpp`…).
Menu **⋮**: importar ficheiros `.ino/.h/.cpp` do telemóvel, descarregar o código em `.zip`, apagar o projeto.

## Importar projeto .zip (aplica tudo e compila)

Botão **📦** no topo, ou menu **⋮ → Importar projeto .zip**. O servidor:
1. lê o zip, que pode ter o projeto dentro de uma pasta ou na raiz;
2. aplica a placa, as opções e as flags do `arduino-web.json`;
3. instala o core e as bibliotecas que faltarem;
4. compila. O `.bin` fica logo em **Resultado** para descarregar.

Se o projeto já existir, é atualizado e a versão anterior fica em `data/backups/` (últimas 10).

Estrutura do zip:
```
pesagem_jcb/
├── pesagem_jcb.ino          ← principal (se tiver outro nome, é detetado e renomeado)
├── config.h, ecra.cpp…      ← outros ficheiros .h/.cpp/.c/.ino
├── arduino-web.json         ← definições (opcional)
└── libraries/               ← bibliotecas privadas deste projeto (opcional, têm prioridade)
    └── TFT_eSPI/…
```

`arduino-web.json` (todos os campos são opcionais):
```json
{
  "name": "pesagem_jcb",
  "fqbn": "esp32:esp32:esp32s3:PSRAM=opi,FlashSize=16M,PartitionScheme=app3M_fat9M_16MB",
  "flags": ["-DUSER_SETUP_LOADED=1", "-DILI9488_DRIVER=1"],
  "libs": ["ADS1115_WE", "RTClib@2.1.4"],
  "cores": ["esp32:esp32"]
}
```
Também aceita `project.json` e o `sketch.yaml` do arduino-cli (`default_fqbn`). Em **⋮ → Exportar projeto**
sai um zip no mesmo formato, que pode voltar a ser importado.

## Usar com um assistente de IA

Podes pedir ao Claude (ou a outro assistente de IA) um projeto que se importa e compila de uma vez.
Cola isto no início do pedido:

```text
Escreve um projeto Arduino para o "simple-arduino-web-compiler" (compila com arduino-cli). Regras:
- Entrega um .zip com uma pasta com o nome do sketch: <nome>/<nome>.ino como ficheiro principal,
  o resto do código em .h/.cpp na mesma pasta.
- Inclui <nome>/arduino-web.json com:
  "fqbn": o ID completo da placa com as opções do menu (ex.: esp32:esp32:esp32s3:PSRAM=opi,FlashSize=16M),
  "libs": bibliotecas do Library Manager do Arduino, com versão fixa "Nome@versão" quando importa,
  "flags": flags -D do compilador (ex.: no TFT_eSPI usa -DUSER_SETUP_LOADED=1 e os defines do driver
  e dos pinos, em vez de editar a biblioteca), "cores": ex.: ["esp32:esp32"].
- Uma biblioteca que não esteja no Library Manager vai dentro de <nome>/libraries/.
- Nada de PlatformIO (o platformio.ini é ignorado).
- No ESP32, usa o core arduino-esp32 atual (API 3.x).
- Pinos, credenciais de Wi-Fi e constantes ficam no config.h, com marcadores no lugar das senhas.
- No fim, indica a placa e as bibliotecas usadas.
```

Depois importa o zip com **📦**: o servidor aplica a placa, as flags e as bibliotecas e compila.

## Bibliotecas

Separador **Libs**: pesquisa no índice oficial, instala a partir de um URL Git ou de um `.zip`.
Ficam em `./data/Arduino/libraries` e são partilhadas por todos os projetos.

**TFT_eSPI sem editar o User_Setup.h:** em *Placa → Flags extra*, põe por exemplo:

```
-DUSER_SETUP_LOADED=1 -DILI9488_DRIVER=1 -DTFT_MISO=13 -DTFT_MOSI=11 -DTFT_SCLK=12 -DTFT_CS=10 -DTFT_DC=9 -DTFT_RST=8 -DLOAD_GLCD=1 -DLOAD_FONT2=1 -DLOAD_FONT4=1 -DSPI_FREQUENCY=40000000
```

As flags aplicam-se ao projeto e às bibliotecas, só naquele projeto.

## Cores

Separador **Cores**: instalar/remover/atualizar. Para ESP8266 ou RP2040, adiciona primeiro o URL indicado
na própria página. O `merged.bin` só é gerado pelo core ESP32 **3.x**.

## Notas

- Tudo fica em `./data` (projetos, cores, bibliotecas, binários). Para backup, copia essa pasta.
- A primeira compilação de cada projeto ESP32 demora 1-3 min; as seguintes são incrementais (segundos).
- `cpus: "2.0"` no compose limita a compilação para não prejudicar o Frigate. Ajusta se quiseres mais rapidez.
- Só se faz uma compilação/instalação de cada vez; as outras ficam em fila.
- Não exponhas a porta à internet. Se precisares de acesso de fora, usa VPN (WireGuard/Tailscale).
- Atualizar o `arduino-cli`: `docker compose build --pull --no-cache && docker compose up -d`.

## Aviso

Este software é fornecido "tal como está", sem qualquer garantia. **Usa por tua conta e risco.** O autor
não é responsável por danos em dispositivos, equipamentos ou outros danos resultantes do seu uso ou do
firmware compilado com ele.
