# Desktop Tutor AI

Um tutor de estudos para Windows. Você escolhe uma janela ou região da tela, o app lê a questão no próprio computador e, se você autorizar, uma IA explica. Também dá para mandar a mesma questão a várias IAs e fazê-las debater até chegarem a um consenso.

Feito com Python, Qt (PySide6) e SQLite. A leitura da tela é local, com RapidOCR. As respostas vêm do Claude ou de modelos com plano grátis no Groq, no Google e no OpenRouter.

![Painel com um debate entre duas IAs e a tela que pede autorização antes do envio](docs/tela.png)

*Questão de exemplo, com respostas reais do GPT-OSS e do Qwen.*

## O que ele faz

- **Lê a tela só quando você pede**, por botão ou atalho, e cobre campos de senha antes da leitura.
- **Ensina de seis modos**: explica sem dar o resultado, resolve, dá dicas, revisa a sua solução, cria exercícios ou resume.
- **Compara IAs**: cada uma responde sem ver as outras e, no debate, testa as conclusões das demais como hipóteses.
- **Pede autorização a cada envio**, mostrando o conteúdo, para onde vai e o que cada serviço faz com ele.
- **Guarda o histórico criptografado** no seu computador.

## Como rodar

Precisa de Windows 10 ou 11 e Python 3.12 ou mais novo.

1. Clique em **Code > Download ZIP**, extraia a pasta e abra `iniciar.cmd`. Na primeira vez, ele instala os componentes em `%USERPROFILE%\.venvs\desktop-tutor`.
2. Conecte pelo menos um serviço. Para usar de graça, crie uma chave no [Groq](https://console.groq.com/keys) e cole em **Comparar > Chaves > Groq**. Para o Claude, veja [Acesso ao Claude](#acesso-ao-claude).

## Como usar

1. Escolha a janela na lista e clique em **Ler janela**, ou clique em **Ler região** e arraste. Esc cancela.
2. Confira o texto identificado e corrija se precisar.
3. Escolha o modo, escreva a pergunta e clique em **Perguntar ao Claude** ou tecle Enter (Shift+Enter quebra a linha). Sem pergunta, vale o pedido padrão do modo. O app mostra o que será enviado e só envia se você autorizar.
4. **Encerrar captura** descarta a imagem e o texto.

| Modo | O que faz |
|---|---|
| Professor (padrão) | Explica o conceito, os passos e um exemplo parecido, sem entregar o resultado da questão |
| Resolução | Resolve o exercício inteiro e confere o resultado |
| Dica | Dá uma pista por vez, cada uma um pouco mais direta |
| Revisão | Analisa a sua solução, colada no campo ou visível na tela |
| Prática | Cria três exercícios parecidos e corrige as suas respostas |
| Resumo | Resume o conteúdo da tela |

O Claude lembra das respostas anteriores até você ler outra tela ou clicar em **Nova conversa**. Em prova ou avaliação em andamento, a instrução em todos os modos é só explicar conceitos gerais.

Lacunas de completar (`____`) costumam sumir na leitura. Reescreva-as no texto ou envie também a imagem.

**Atalho:** `Ctrl+Shift+F9` lê a janela em uso e mostra o painel sem tirar o foco dela. Para trocar, clique em **Atalho**.

**Ocultar:** o painel vai para o ícone "T" ao lado do relógio (talvez dentro da setinha). Clique no ícone, use o atalho ou abra `iniciar.cmd` de novo para trazê-lo de volta. O X da janela encerra o app.

**Histórico:** conversas, comparações e debates ficam na aba Histórico, onde você pode abrir para continuar, excluir ou apagar tudo. Um debate feito com imagem pode ser lido depois, mas não continuado, porque a imagem não é guardada.

## Comparar IAs

A aba **Comparar** funciona mesmo sem o Claude configurado:

1. Marque duas ou mais IAs. Em **Chaves**, cole a chave de cada serviço; a janela mostra onde criá-la.
2. Clique em **Comparar**. Cada uma responde à mesma tela, pergunta e modo, sem ver as outras.
3. Clique em **Debater**, principalmente se elas discordarem. Em cada rodada, cada IA recebe todas as respostas sem saber de quem são, resolve a questão do zero, testa cada conclusão como uma hipótese e aponta o passo em que as respostas se separam.
4. O debate para quando todas chegam à mesma resposta final, ou depois de 3 rodadas. Sem consenso, clique em **Debater** de novo para mais 3.

No topo aparece o caminho de cada IA, por exemplo: alternativa B → alternativa A. **Consenso não é prova:** elas podem errar juntas, então confira com o gabarito. O debate chega ao resultado mesmo no modo Professor.

Uma autorização cobre até 3 rodadas, sempre com a mesma pergunta e a mesma tela; muda só o que as próprias IAs escrevem. **Parar** e **Encerrar captura** cancelam as rodadas que faltam. No plano grátis, uma rodada pode esperar mais de um minuto pelo limite, principalmente a do Qwen, e cada nova tentativa pode contar no total do dia. A comparação não usa as respostas anteriores da conversa.

| IA | Chave | Limite grátis | Lê imagem | O que o serviço faz com o conteúdo |
|---|---|---|---|---|
| GPT-OSS 120B e Qwen 3.8 27B | [Groq](https://console.groq.com/keys), uma só para as duas | 100 pedidos por dia e 8 mil tokens por minuto, por modelo | Só o Qwen | Por padrão não guarda; pode registrar por até 30 dias em falha ou abuso |
| Gemini Helium | [Google AI Studio](https://aistudio.google.com/apikey) | Varia por conta | Sim | Usa para melhorar produtos, e revisores humanos podem ler |
| GLM 5.3 | [OpenRouter](https://openrouter.ai/settings/keys) | 50 pedidos por dia | Não | Pode guardar e treinar com ele |
| Claude | A mesma da pergunta normal | Pago | Sim | Retém por 30 dias |

Dados conferidos nas páginas oficiais em 25/12/2026: [Groq](https://console.groq.com/docs/rate-limits), [Gemini](https://ai.google.dev/gemini-api/docs/pricing) e [OpenRouter](https://openrouter.ai/docs/faq). Planos grátis mudam sem aviso.

- O uso só é grátis em contas sem cobrança ativada. Com cobrança no Groq ou no Google, a mesma chave gera custo.
- Os [termos da API do Gemini](https://ai.google.dev/gemini-api/terms) exigem 18 anos e a destinam a uso profissional ou por desenvolvedores, não a consumo pessoal. Por isso ela vem desmarcada.
- O OpenRouter pode exigir que você permita, nas configurações de privacidade da conta, provedores que treinam com os dados.

## Acesso ao Claude

O uso é cobrado na conta do Claude Console, separada do claude.ai. Há duas formas de entrar:

```powershell
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Ou crie uma chave de API no Console e cole em **Chave do Claude**. Ela fica no Gerenciador de Credenciais do Windows e tem prioridade sobre as outras formas.

## Privacidade

- A captura só acontece quando você clica ou usa o atalho. Não há captura contínua nem registro de teclado: o Windows avisa o app somente sobre a combinação escolhida.
- Imagens ficam só na memória e nunca são gravadas em disco.
- O histórico guarda pergunta, texto da tela e respostas, inclusive as das comparações e dos debates, em `%USERPROFILE%\.desktop-tutor\historico.db`, cifrados pelo Windows. Quem copiar o arquivo ou usar outra conta não consegue ler; quem estiver usando a sua conta aberta consegue. Datas e quantidade de perguntas não são cifradas. Se a senha do Windows for redefinida à força por um administrador, o histórico pode ficar ilegível. Só entram dúvidas que receberam resposta. Para não guardar, desmarque a opção na aba Histórico. O que você apaga é sobrescrito no arquivo.
- Campos de senha são cobertos antes da leitura. Se o app não conseguir verificar a janela, ele não captura.
- Números de cartão e CPFs válidos reconhecidos na leitura são ocultados do texto e da imagem.
- Bancos e gerenciadores de senha comuns são bloqueados pelo nome.
- Cada pergunta reenvia a tela e as respostas anteriores da conversa, e a tela de autorização mostra tudo.
- Cada envio exige autorização. **Perguntar ao Claude** envia somente para a API da Anthropic; o modelo padrão, Claude Opus 5.6, exige retenção dos dados por 30 dias.
- A aba **Comparar** envia somente para as IAs marcadas, e a autorização lista cada uma e o que ela faz com os dados. Alguns planos grátis usam o conteúdo para treinar. No debate, a autorização vale para até 3 rodadas com a mesma tela. Depois de encerrar a captura, a tela não pode mais ser enviada.

**Limites dessa proteção:** ela não reconhece uma senha exibida em texto comum (por exemplo, com "mostrar senha" ligado), um banco cujo nome não esteja na lista, nem saldos, nomes e endereços. Confira a tela de autorização antes de enviar.

## Configuração

Crie `%USERPROFILE%\.desktop-tutor\config.json` com o que quiser mudar. As listas informadas substituem as padrão, que estão em [settings.py](src/desktop_tutor/settings.py).

```json
{
  "model": "claude-opus-5-6",
  "effort": "medium",
  "hotkey": "Ctrl+Shift+F9",
  "save_history": true,
  "compare": ["gpt-oss", "qwen"],
  "free_models": {"gemini": "gemini-4-hydrogen"},
  "blocked_processes": ["keepass", "bitwarden"],
  "blocked_titles": ["internet banking", "nubank"]
}
```

`free_models` troca o modelo de uma IA grátis (`gpt-oss`, `qwen`, `gemini` ou `glm`), útil quando o serviço aposenta um deles. No OpenRouter só são aceitos modelos grátis.

## Como funciona

```
atalho ou botão
      │
captura da janela ou região ── cobre senhas; na dúvida, não captura
      │
OCR local (RapidOCR) ── texto editável; oculta cartões e CPFs
      │
autorização do usuário ◀── único caminho de saída de dados
      │
Claude  ou  comparação: respostas independentes ──▶ debate em rodadas ──▶ consenso
      │
painel lateral ──▶ histórico criptografado (SQLite + DPAPI)
```

## Decisões técnicas

- **Uma única saída.** Todo envio passa por `outbound.py`, que só libera o conteúdo exato que a pessoa autorizou, para o destino que ela viu, uma vez. No debate, a autorização cobre um número fixo de rodadas com a mesma tela.
- **Na dúvida, não captura.** Se o app não consegue verificar os campos de senha, ou se a janela se mexe durante a captura, a imagem é descartada.
- **Debate no lugar de votação.** Na primeira versão as IAs votavam na melhor resposta, identificada por letra, que se confundia com as alternativas da questão. Agora as respostas levam números sorteados, e cada IA precisa resolver do zero e apontar o passo em que as outras erram.
- **Consenso conferido pelo código.** Cada IA termina com uma linha de resposta final, e o app compara essas linhas. Na dúvida, diz que não houve consenso.
- **Sem se esconder de fiscalização de prova.** O painel não usa o recurso do Windows que o deixaria invisível em gravações de tela.

## Medição

Em 25/12/2026, com 12 questões originais de computação ([questoes.py](tests/questoes.py)) no plano grátis do Groq:

| | GPT-OSS 120B | Qwen 3.8 27B |
|---|---|---|
| Respostas certas | 12 de 12 | 9 de 9 |
| Sem resposta, por limite de pedidos | 0 | 3 |

Sete debates foram até o fim com as duas IAs, todos com a resposta certa. Como elas não discordaram em nenhuma questão, a medição **não mostra** se o debate corrige erros. Isso pede questões mais difíceis.

## Testes

```powershell
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m pip install -e ".[dev]"
& "$HOME\.venvs\desktop-tutor\Scripts\python.exe" -m pytest
```

São 175 testes. Eles usam servidores locais que imitam as APIs, então não gastam créditos. Alguns abrem janelas fictícias na tela por cerca de um minuto; para pular esses, use `-m "not desktop"`.

## Arquivos

```
src/desktop_tutor/
  capture.py       captura de janela e região
  protection.py    campos de senha, cartões, CPFs e apps bloqueados
  ocr.py           leitura local e reconstrução da indentação
  outbound.py      autorização e saída única de dados
  claude.py        Claude pela API
  free.py          Groq, Gemini e OpenRouter
  compare.py       respostas independentes, debate e consenso
  modes.py         instruções dos seis modos e do debate
  history.py       histórico criptografado
  ui.py            painel, autorização e bandeja
  ui_compare.py    aba Comparar
tests/             testes e questões com gabarito
docs/PLANO.md      testes de viabilidade, decisões e próximas etapas
```

## Limitações

- Testado só no Windows 11, com um monitor a 100% de escala. A máscara de senhas em navegador foi testada apenas no Edge.
- As respostas do Claude ainda não foram avaliadas com uso real; as do GPT-OSS e do Qwen, só na medição acima.
- A leitura e as IAs podem errar. Confira o texto lido e a resposta.
- Ainda não há instalador, modelo local nem o modo que acompanha uma janela e sugere melhorias. Veja o [plano](docs/PLANO.md).

## Como foi feito

Projeto de estudo, desenvolvido com ajuda do Claude Code: eu defini o que ele deveria fazer, testei e pedi as mudanças, e o Claude Code escreveu a maior parte do código. Não tem vínculo com a Anthropic, o Groq, o Google ou o OpenRouter.

Licença [MIT](LICENSE).
