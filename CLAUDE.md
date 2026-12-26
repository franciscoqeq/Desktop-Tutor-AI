# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Projeto

Desktop Tutor AI: tutor de estudos para Windows 10/11, com captura de tela controlada pelo usuário. Interface, documentação e respostas do agente em português do Brasil.

Captura, leitura, painel lateral, conexão com o Claude, os seis modos e a comparação entre IAs estão prontos. GPT-OSS e Qwen foram medidos com `tests/questoes.py`; o Claude ainda não foi avaliado, por falta de credencial. As próximas etapas e as decisões estão em [docs/PLANO.md](docs/PLANO.md); o uso, no [README.md](README.md).

## Comandos

O ambiente fica fora do projeto porque o caminho desta pasta estoura o limite de 260 caracteres do Windows com um `.venv` interno. `python` puro é o atalho da Microsoft Store e falha.

```powershell
py -3.13 -m venv "$HOME\.venvs\desktop-tutor"
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m pip install -e ".[dev]"
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m desktop_tutor
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m pytest -m "not desktop"
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m pytest tests/test_ocr.py::test_blank_image
& "$HOME\.venvs\desktop-tutor\Scripts\ruff.exe" check .
& "$HOME\.venvs\desktop-tutor\Scripts\ruff.exe" format .
```

Os testes `desktop` abrem janelas fictícias por cerca de 1 minuto na tela do usuário e não podem rodar em paralelo entre si; o marcado `browser` abre o Edge com perfil temporário. Nenhum teste usa a API real: `test_outbound.py` e `test_compare.py` sobem servidores locais que as imitam.

## Arquitetura

`ui.py` coordena tudo e `ui_compare.py` é a aba Comparar; os demais módulos não conhecem a interface.

1. `capture.py` captura entre duas localizações iguais dos campos de senha (`_grab_when_still`). Se algo se moveu no meio, a imagem é descartada, porque a máscara cairia no lugar errado.
2. `protection.py` localiza senhas por UI Automation e **falha fechada**: qualquer erro vira `ProtectionError` e impede a captura. Também oculta cartões e CPFs.
3. `ocr.py` lê, monta o texto pelas coordenadas e cobre na imagem os trechos ocultados.
4. `outbound.py` é o único caminho de saída. `approve()` registra o hash do conteúdo exato com cada destino e só pode ser chamado após o clique do usuário; `send()` consome essa autorização uma vez. Exceção: `approve(..., rounds=n)` cobre n rodadas do debate com a mesma pergunta e tela, em que só `analyses` (texto das próprias IAs) muda; `revoke()` anula o que sobrar. Um novo provedor implementa `Provider` (com `notice`, o que ele faz com os dados, exibido na autorização) e entra por aqui.
5. `claude.py` é o provedor atual. O prompt, comum a todas as IAs, fica em `prompt.py`: `SYSTEM` (regras comuns e integridade acadêmica) mais a instrução do modo, de `modes.py`. As respostas anteriores vão só como texto, sem blocos de raciocínio.
6. `history.py` guarda só texto, em SQLite, um registro por resposta (`turnos`) e um por comparação, regravado a cada etapa (`comparacoes`), cifrado com a DPAPI do Windows e com `secure_delete`; `redact()` é aplicado de novo antes de gravar, porque o usuário edita os campos.
7. `hotkey.py` e `single_instance.py` recebem avisos do Windows por filtros de eventos nativos do Qt, na thread da interface.
8. `free.py` tem as IAs de plano grátis (Groq, Gemini, OpenRouter), todas no formato chat completions. `compare.py` guarda a rodada: respostas independentes e, com nova autorização, debate em rodadas (`DEBATE`, que não é um modo de estudo) até `find_consensus` achar a mesma resposta final. As respostas vão identificadas por números sorteados, nunca por letras, que se confundem com as alternativas da questão.

O plano grátis do Groq conta 8 mil tokens por minuto, somando o pedido e o máximo reservado à resposta; por isso os limites baixos em `_groq()`. No OpenRouter, um modelo sem `:free` é cobrado, e `settings.py` o recusa.

O usuário costuma deixar o app aberto. Nos testes, passe sempre `History` e `config_path` temporários ao `MainWindow` e use um atalho diferente do padrão, para não tocar nos dados dele nem disputar o atalho.

O painel só some e volta sozinho no fluxo de região (`_selecting_region`). Fora dele, uma captura não pode reexibir um painel que o usuário ocultou. O atalho mostra o painel sem ativá-lo.

Uma nova captura troca `self._conversation`; a resposta em andamento continua na conversa em que nasceu, por isso os callbacks recebem a conversa como argumento.

`tests/questoes.py` tem questões originais de computação com gabarito. Medem o OCR e as respostas das IAs.

Captura, OCR e envio rodam em threads (`_Task`), e os resultados voltam por sinais. `_generation` muda a cada captura ou encerramento; todo resultado com geração antiga precisa ser descartado.

## Regras que o código não pode violar

Vêm da especificação do usuário e valem para qualquer funcionalidade:

- Nenhuma captura sem ação do usuário. Captura contínua só existe no modo Analista, ligado pelo usuário para uma janela escolhida, com indicador sempre visível, pausa e encerramento imediatos.
- Sem keylogging. O atalho global usa `RegisterHotKey`, nunca hook de teclado.
- Nenhuma imagem ou texto capturado sai da máquina sem autorização. A verificação fica em um único ponto, por onde passa todo envio externo.
- Campos de senha são mascarados na imagem **antes** de OCR, gravação ou envio.
- O aplicativo não altera arquivos, não executa comandos e não controla outros programas sem aprovação explícita.
- Em avaliação formal em andamento: só explicação conceitual geral, sem resposta direta nem preenchimento de alternativas.
- **Não use `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` no painel.** Isso o esconderia também de softwares de fiscalização de prova. Para o painel não aparecer na captura do próprio app, capture pela janela alvo ou oculte o painel durante a captura de região.

## Fatos medidos que orientam o código

- `PrintWindow` com a flag `2` captura a janela mesmo coberta por outra. Testado com Qt e Edge; `windows-capture` (Windows.Graphics.Capture, por `window_hwnd`) é a reserva para apps acelerados por GPU.
- Janelas protegidas por `WDA_MONITOR` voltam totalmente pretas. Trate como "app bloqueia captura", não como erro, e não tente contornar.
- O OCR do Windows (~10 ms) é ótimo em português corrido, mas perde linhas de código e símbolos matemáticos. Serve para detectar mudança de conteúdo, não para ler questões.
- O RapidOCR (~0,7 s em CPU) lê bem código, SQL e matemática. Os modelos vêm no pacote e funcionam offline. Rode fora da thread da interface.
- O classificador de rotação do RapidOCR (`use_cls`) lia linhas boas de cabeça para baixo e está desligado. Lacunas (`____`) somem na leitura.
- O texto do RapidOCR perde a indentação. Reconstrua-a pelas coordenadas das caixas, o que é essencial para Python.
- `Ctrl+Alt+Space` já está ocupado nesta máquina. `RegisterHotKey` pode falhar, e a interface precisa avisar e permitir outra combinação.
- Navegadores Chromium e apps Electron só montam a árvore de acessibilidade após a primeira consulta, e alguns têm uma página externa vazia com o conteúdo em outra. Consultar cedo demais devolve "nenhuma senha"; `_wait_browser_tree` existe por isso.
- `win32api.GetCursorPos` dá pixels físicos em qualquer escala de tela; as coordenadas de evento do Qt são lógicas.
- Sem credencial, o SDK da Anthropic lança `TypeError`, não um erro próprio.
