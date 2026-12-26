# Desktop Tutor AI: viabilidade e plano

Testes feitos em 25/12/2026, nesta máquina: Windows 11 Pro, Ryzen 5 5600X, 16 GB de RAM, RTX 2060 com 6 GB, tela 1920×1080 a 100%. Foram usadas somente janelas fictícias criadas para o teste.

## 1. O que foi verificado

| Recurso | Resultado |
|---|---|
| Captura de janela | Funciona, mesmo com a janela coberta por outra |
| Captura de região | Funciona |
| API moderna de captura (Windows.Graphics.Capture) | Funciona e encerra sob comando |
| App que bloqueia captura | A imagem volta preta, e o app vai respeitar o bloqueio |
| Atalho global sem keylogging | `Ctrl+Shift+F9` livre; `Ctrl+Alt+Space` já ocupado |
| Detecção de campo de senha | Funciona, com a posição exata para mascarar |
| Cofre de credenciais do Windows | Disponível para guardar a chave de API |
| Verificar se a janela mudou | Cerca de 17 ms por verificação |

### OCR local

Semelhança com o texto original, ignorando espaços e quebras de linha (1,000 = idêntico), com a imagem ampliada 2×. É uma amostra por tipo, com texto nítido de 12 pt:

| Conteúdo | OCR do Windows | RapidOCR |
|---|---|---|
| Português | 1,000 | 1,000 |
| Python | 0,840 | 1,000 |
| SQL | 0,971 | 1,000 |
| Matemática | 0,865 | 0,991 |
| Tempo | 9 a 15 ms | 636 a 827 ms |

### Ainda não testado

- Resposta real do Claude, do Gemini e do GLM, por falta de credencial. Os pedidos foram conferidos com servidores locais que imitam as APIs. O Groq foi testado de verdade (veja a etapa 3).
- Captura e detecção de senha no Office, em IDEs e em navegadores além do Edge.
- Windows 10, vários monitores e escala de tela diferente de 100%.
- Fórmulas complexas, letra manuscrita e texto pequeno.

## 2. Tecnologias

- **Interface: Python + PySide6.** Captura, OCR e UI Automation já funcionam em Python. Tauri exigiria Rust e Node, que não estão instalados, além de um processo Python à parte.
- **OCR: RapidOCR** para leitura e **OCR do Windows** para detectar mudanças.
- **Histórico: SQLite local**, com texto por padrão e imagens só se o usuário quiser.
- **Sem servidor próprio.** O app fala direto com o provedor por HTTPS. Um backend intermediário seria mais um lugar por onde os seus dados passam.

### Modelo de IA (decidido: Claude primeiro, local depois)

| | Claude pela API | Modelo local (Ollama) |
|---|---|---|
| Privacidade | Conteúdo sai da máquina, com autorização | Nada sai da máquina |
| Qualidade das explicações | Mais alta (esperado, não medido) | Menor nos modelos que cabem em 6 GB (esperado, não medido) |
| Custo | Pago por uso, em conta do Claude Console | Gratuito |
| Instalação | Conta e credencial | Ollama e download de cerca de 3,3 GB (Qwen3-VL 4B) |

Custo estimado com Claude Opus 5.6 (US$ 4 por milhão de tokens de entrada e US$ 20 de saída): uma tela 1920×1080 usa 2.691 tokens, cerca de US$ 0,011. Uma resposta de 1.500 tokens custa US$ 0,03. São aproximadamente **US$ 0,04 por pergunta com imagem**, ou mais quando o raciocínio for longo. Esse modelo exige retenção dos dados por 30 dias, o que precisa constar na política de privacidade.

**Recomendação:** uma interface única de provedor, com Claude primeiro e Ollama como opção offline. Enviar só o texto do OCR quando ele bastar, e a imagem apenas para gráficos, diagramas e fórmulas.

## 3. Arquitetura

```
Atalho ou painel
      │
  Captura (janela ou região)
      │
  Proteção: mascara senhas, bloqueia apps da lista
      │
  OCR local ──► Texto identificado, editável no painel
      │
  Integridade: estudo ou avaliação formal?
      │
  Autorização de envio  ◄── único caminho para fora da máquina
      │
  Provedor (Claude ou Ollama) + modo escolhido
      │
  Painel lateral ──► Histórico (SQLite)
```

Os seis modos (Professor, Resolução, Dica, Revisão, Prática e Resumo) são instruções diferentes sobre o mesmo fluxo.

### Modo Analista

Acompanha o trabalho e aponta erros e melhorias sem que o usuário precise pedir a cada vez:

1. O usuário liga o modo e escolhe **uma janela**. Não há captura da tela inteira.
2. Um indicador fica visível o tempo todo, com botões de pausar e encerrar.
3. A verificação de mudanças é local. O modelo só é chamado quando o conteúdo muda e fica estável por alguns segundos.
4. A autorização de envio vale só para aquela sessão e aquela janela, com limite de análises por hora.
5. O modo pausa ao detectar campo de senha, app da lista bloqueada, bloqueio do Windows ou inatividade.
6. Ele não inicia com o Windows, não guarda as imagens e apenas sugere, sem alterar nada.

### Integridade acadêmica

O app procura sinais de avaliação (termos como "prova" e cronômetro) e, na dúvida, pergunta ao usuário. Em avaliação, limita-se a conceitos gerais e desliga o modo Analista. A detecção não é infalível. O painel nunca se esconde de softwares de fiscalização.

## 4. Etapas

1. **Captura e leitura (concluída, junto com o provedor Claude e a autorização de envio):** seleção de janela e região, máscara de senhas, OCR, reconstrução de indentação, testes.
2. **Painel lateral (concluída):** conteúdo, perguntas, histórico, ocultar, encerrar e atalho configurável.
3. **Agente professor (modos e memória da conversa concluídos):** faltam avaliar as explicações reais com as questões de `tests/questoes.py` e detectar no próprio app sinais de avaliação. O modelo local entra depois.
   - **Comparação entre IAs (concluída):** a mesma questão para Claude e IAs grátis, com debate em rodadas até o consenso. A votação original foi trocada depois do primeiro uso real, em 25/12/2026: numa questão em que as IAs discordaram, o resultado não ajudou a achar a certa. 

     Medição de 25/12/2026 no Groq grátis, com as 12 questões de `tests/questoes.py` no modo Resolução: GPT-OSS 120B acertou 12 de 12; Qwen 3.8 27B acertou as 9 que respondeu, e nas outras 3 não respondeu por limite de pedidos. Sete debates tiveram as duas IAs até o fim, todos com consenso e resposta certa; em outros dois, o Qwen parou no limite. Como não houve nenhuma discordância, **falta medir se o debate corrige erros**, o que exige questões mais difíceis.
4. **Modo Analista.**
5. **Entrega:** executável, README, política de privacidade e testes completos.

Critérios de aceitação:

- Nenhum envio externo sem autorização, comprovado com um provedor falso que registra as chamadas.
- Captura encerrada em até 1 segundo após o comando.
- Senha fictícia ausente da imagem, do OCR, do banco e do envio.
- OCR com semelhança de pelo menos 0,95 em um conjunto fixo de questões.
- Precisão das explicações conferida em um conjunto de questões com gabarito, por disciplina.
- Painel sem roubar o foco do aplicativo em uso.
