<h1 align="center">jobbot</h1>

<p align="center">
  <strong>Agente pessoal de candidaturas a vagas, de qualquer área, nível e país, rodando na sua máquina.</strong><br>
  Busca, avalia, prepara e acompanha candidaturas todo dia, sem inventar nada sobre você.
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="uv" src="https://img.shields.io/badge/uv-gerenciador-DE5FE9">
  <img alt="Playwright" src="https://img.shields.io/badge/Playwright-navegador-2EAD33?logo=playwright&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-local-003B57?logo=sqlite&logoColor=white">
  <img alt="Testes" src="https://img.shields.io/badge/testes-956%20passando-brightgreen">
  <img alt="Licença MIT" src="https://img.shields.io/badge/licen%C3%A7a-MIT-blue">
</p>

---

Todo dia ele:

1. busca vagas em fontes públicas;
2. filtra por regras e pontua de 0 a 100 com o Claude (`claude -p`);
3. prepara a candidatura com o seu currículo e uma carta adaptada à vaga, e envia ou não conforme o modo;
4. acompanha os processos pelo seu e-mail e pelos portais;
5. cria pendências para o que só você pode fazer (testes, entrevistas, vídeos), com material de treino;
6. gera um relatório em `reports/AAAA-MM-DD.md` e, se você quiser, avisa pelo Telegram ou por e-mail.

```mermaid
flowchart LR
    A[Fontes públicas<br>Greenhouse, Lever...] --> B[Regras<br>senioridade, local,<br>eliminatórios]
    B --> C[Avaliação com Claude<br>requisitos e evidências]
    C --> D[Candidatura<br>carta, respostas,<br>currículo adaptado]
    D -->|dry-run / aprovação / auto| E[Formulário]
    E --> F[Acompanhamento<br>e-mail e portais]
    F --> G[Relatório do dia<br>pendências e funil]
```

## Destaques

- **Nada inventado, conferido no código.** Cada afirmação de carta, resposta, resumo do currículo ou história de
  entrevista precisa de um trecho literal dos seus documentos. Termo técnico, empresa ou número que não esteja lá
  derruba o texto.
- **Avaliação de cada vaga** com tabela de requisitos, citação da vaga, sua evidência, lacunas e como lidar com elas.
- **Currículo adaptado por vaga** em PDF compatível com ATS, no idioma da vaga, que só reordena o que já existe.
- **Seguro por padrão.** Começa em `dry-run`, para em CAPTCHA, senha, salário e dados sensíveis, nunca candidata
  duas vezes e respeita `robots.txt` e termos de uso.
- **Acompanha o processo.** Lê o e-mail (só leitura), detecta etapas, cria pendências com prazo, gera material de
  treino e rascunhos de follow-up.
- **Tudo local e auditável.** SQLite com o registro de cada ação; seus dados nunca entram no git.

## O que ele nunca faz

- Inventar fatos. Cartas, respostas e rascunhos usam só o que está em `config/profile.yaml`,
  `config/facts.yaml` (fatos que você confirmou) e `documents/`. Cada afirmação passa por uma checagem de
  evidência antes de ser usada.
- Publicar ou enviar mensagens por você. Rascunhos de LinkedIn e posts ficam no relatório para você revisar.
- Resolver testes ou avaliações por você. Ele detecta, registra prazo e link, avisa e gera exercícios **de treino**.
- Enviar sem você decidir. O modo padrão é `dry-run`; trocar de modo é decisão sua.
- Ler, guardar ou digitar senhas. Login em portais é feito por você, no navegador. Campo de senha faz o
  preenchimento parar.
- Contornar CAPTCHA ou bloqueio anti-bot. Ele para e chama você.
- Responder pretensão salarial, dados sensíveis ou perguntas ambíguas sem você. Ele para e sinaliza.
- Candidatar duas vezes à mesma vaga. Envio com resultado incerto nunca é repetido sozinho.
- Coletar de sites cujos termos de uso proíbem. Essas fontes ficam desligadas.

## Instalação

Precisa de Python 3.11+, [uv](https://docs.astral.sh/uv/) e do [Claude Code](https://claude.com/claude-code)
instalado e logado (o comando `claude` precisa funcionar no terminal).

```bash
cd jobbot
uv sync
uv run playwright install chromium
```

## Configuração

1. **Perfil**: copie `config/profile.example.yaml` para `config/profile.yaml` e troque pelos seus dados.
   Tudo ali é tratado como verdade. Use `facts` para fatos verdadeiros que não estão no currículo.
   Enquanto o e-mail terminar em `@exemplo.com`, nenhum envio real acontece.
2. **Documentos**: coloque o currículo (PDF ou DOCX) em `documents/` e aponte `documents.resume` para ele.
   Se tiver um currículo em inglês, aponte `documents.resume_en`: as vagas escritas em inglês usam ele na
   pontuação, na carta e no anexo. Histórico, portfólio etc. vão em `documents.extras`. PDFs gerados em LaTeX
   funcionam: os acentos soltos que a extração de texto produz são corrigidos.
3. **Preferências**: `config/settings.yaml` tem o padrão do repositório: modo, score mínimo, limite diário,
   fontes, acompanhamento por e-mail, notificações e resposta automática. Não edite esse arquivo: ele vai para o
   git e os testes usam ele. Escreva só o que muda para você em `config/settings.local.yaml` (fora do git), que é
   combinado por cima, chave a chave (listas são substituídas inteiras):

   ```yaml
   # config/settings.local.yaml
   min_score: 75
   sources:
     himalayas:
       enabled: true
   tracking:
     email: true
   ```
4. **Segredos (opcional)**: copie `.env.example` para `.env`. Só é preciso para ler e-mail (IMAP), enviar
   e-mail (SMTP) ou usar o Telegram. Use uma *senha de app* do seu provedor, nunca a senha principal.

Confira tudo com:

```bash
uv run jobbot status
```

## Primeiro uso

```bash
uv run jobbot search     # busca vagas
uv run jobbot score      # filtra e pontua
uv run jobbot apply      # em dry-run: preenche sem enviar
uv run jobbot report     # relatório do dia
```

Em dry-run, cada candidatura fica em `data/applications/<id>/`:

- `pacote.md`: link, score, avaliação da vaga, carta e respostas prontas;
- `carta.txt`: carta usada no formulário;
- `curriculo-adaptado.pdf`: seu currículo reordenado para a vaga;
- `formulario.png`: o formulário preenchido, sem envio e sem anexos.

Quando o resultado parecer bom, passe para `approval`: `uv run jobbot apply --mode approval` mostra cada
candidatura e pergunta antes de enviar. Rodando agendado, sem terminal, elas ficam esperando
`jobbot approve <id>`. Use `auto` só quando confiar no que está sendo enviado.

| Modo | O que acontece |
|---|---|
| `dry-run` (padrão) | Prepara e preenche, nunca envia. Você pode enviar depois com `jobbot approve <id>`. |
| `approval` | Pede sua confirmação para cada envio. |
| `auto` | Envia sozinho as vagas com score acima de `min_score`, até `daily_application_limit` por dia. |

## Área, nível e localidade

O padrão do `profile.example.yaml` é estágio e júnior em tecnologia no Brasil, mas tudo vem do seu perfil:

- **Nível** (`seniority`): `estagio`, `trainee`, `junior`, `pleno`, `senior` e `lider`, reconhecidos no título em
  português, inglês e espanhol ("Pasante", "Semi Senior", "Staff", "Tech Lead"...). A vaga só é descartada se o
  título trouxer um nível que não está no perfil. Título sem nível vai para o Claude. Quem busca `junior` também
  aceita trainee.
- **Área e cargos** (`area`, `target_roles`, `role_synonyms`): a área entra nos textos para o Claude, e os cargos
  e sinônimos contam como palavra-chave no título. Para outra área, troque também `keywords` e `stack`.
- **Países** (`locations.countries`, códigos ISO, padrão `[BR]`): vaga em outro país é descartada, inclusive remota
  ("Remote - US"). Regiões são entendidas: "LATAM", "Europe", "EMEA", "Americas", "Worldwide"...
- **Cidades** (`locations.cities`): vaga presencial ou híbrida precisa citar uma delas. Não existe raio em km
  (exigiria geocodificação): liste as cidades próximas que você aceita.
- **Mudança** (`locations.relocation`): cidades para onde você aceita se mudar e a partir de quando (`after`,
  AAAA-MM). Antes da data, vaga presencial ou híbrida nelas é descartada, menos trainee: o programa abre
  inscrição meses antes, e a turma pode começar depois da mudança.
- **Contrato** (`contract_types`): `estagio`, `clt`, `pj`, `temporario`, `freelance`. Vazio aceita todos. Só o tipo
  escrito no título descarta; o da descrição o Claude avalia.
- **País de residência** (`personal.country`): o país escolhido nos formulários.

## Avaliação de cada vaga

Antes do Claude, regras descartam o que não serve: senioridade, local, anos de experiência, palavras negativas e
os seus `dealbreakers` (critérios eliminatórios, como "contrato PJ"). O que passa é avaliado e ganha um arquivo
`reports/vagas/<id>.md`, com o link no relatório do dia e no pacote da candidatura:

- **Requisitos**: até 12, cada um com o peso na vaga (crítico, alto, relevante, desejável), se você atende e a
  evidência nos seus documentos. O peso vem do texto da vaga: se o Claude não citar o trecho literal, o peso é
  tratado como estimativa e não pode ser crítico. Evidência que não está nos seus documentos é descartada.
- **Lacunas e como lidar**: para cada requisito importante que falta, uma forma honesta de lidar.
- **Alertas** e **legitimidade**: sinais de vaga fantasma (publicação antiga, descrição genérica...), como sinais
  para você decidir, nunca como acusação.

Antes de candidatar, o jobbot confere se a vaga ainda está aberta. Vaga encerrada não gasta Claude e não fica parada.

A ideia da tabela de requisitos, das lacunas e dos sinais de legitimidade veio do
[career-ops](https://github.com/career-ops-hq/career-ops) (licença MIT).

## Currículo adaptado à vaga

Cada candidatura ganha `curriculo-adaptado.pdf` na pasta do pacote: o seu currículo, no idioma da vaga, com as
linhas mais relevantes primeiro, em um layout simples que sistemas de recrutamento (ATS) leem bem.

- Na primeira vez, o Claude divide o currículo em seções e linhas. O código confere que cada linha existe no
  original; o resultado fica em `data/cv/` até o currículo mudar.
- Para cada vaga, o Claude só escolhe a ordem das linhas. Ele pode reescrever o resumo do topo, mas cada fato
  precisa de evidência literal, e qualquer tecnologia, empresa ou número que não esteja no currículo derruba a
  reescrita: fica o resumo original.
- O pacote mostra quantos requisitos importantes da vaga têm evidência no seu currículo, e quais não têm.

Por padrão o anexo continua sendo o seu PDF original. Para anexar o adaptado, use `cv.upload_tailored: true` no
`settings.yaml`; para não gerar, `cv.tailor: false`. Ideia do [career-ops](https://github.com/career-ops-hq/career-ops).

## Auditoria do currículo e fatos confirmados

`jobbot cv audit` gera `reports/cv-auditoria.md`, sem chamar o Claude. Ele não reescreve nada: aponta o problema,
diz como corrigir (com o trecho LaTeX, quando o PDF vem do LaTeX) e transforma cada ponto fraco de conteúdo numa
**pergunta** para você.

- **Leitura por ATS**: o currículo é lido pelo pypdf (o leitor do jobbot) e, se estiver instalado, pelo Poppler
  (`pdftotext`). O que aparece nos dois é problema do arquivo; o que aparece só no pypdf depende do leitor de cada
  ATS. Confere títulos de seção partidos, termos da sua `stack` grudados ou ausentes, palavras quebradas com hífen,
  acentos montados em pedaços (LaTeX sem `\usepackage[T1]{fontenc}`), páginas e imagens.
- **Conteúdo**: cargo sem nível, bullets sem número, quantidades vagas ("milhares"), adjetivos sem prova, verbos de
  autoria grande ("arquitetou"), resumo que promete mais do que a experiência mostra, projetos sem link.
- **Consistência**: previsão de formatura, idiomas e links comparados com o perfil, e as versões em português e
  inglês comparadas entre si (medidas diferentes para o mesmo resultado).
- **Requisitos das vagas boas**: com vagas já pontuadas (`jobbot score`), lista os requisitos que as vagas acima do
  `min_score` pedem e o currículo não mostra.

A resposta a uma pergunta é um fato verdadeiro. Registre com:

```bash
uv run jobbot fact add "O sistema atende 1.200 usuários internos" --evidence https://github.com/voce/projeto
uv run jobbot fact list
uv run jobbot fact remove 1
```

O fato vai para `config/facts.yaml` (fora do git), entra no perfil junto com os `facts` do `profile.yaml` e passa a
valer em cartas, respostas, histórias e mensagens. A evidência pode ser um link ou um arquivo (que precisa existir).
Cada registro fica na tabela `events`.

## Presença online

`jobbot presence` gera `reports/presenca-online.md`:

- **Rascunhos para o LinkedIn**: 3 headlines (até 220 caracteres), 2 textos para o Sobre (até 2.600) e 3 ideias de
  post, em português e inglês. Passam pela mesma conferência das cartas: texto com termo, número ou evidência que não
  esteja nos seus documentos é descartado e listado. Os limites são os do editor do LinkedIn, conferidos em fontes
  públicas em 2026-12 (não numa página oficial).
- **Checklist do LinkedIn**: o jobbot não acessa o LinkedIn (os termos proíbem automação); a lista é para você.
- **Checklist do GitHub**: lido pela API pública, sem login: bio, website, README de perfil, descrição, README e
  topics dos repositórios, atividade recente e forks. Os repositórios fixados não aparecem na API pública.

`--no-drafts` gera só os checklists, sem chamar o Claude; `--no-github` não lê o GitHub.

## Lacunas e plano de melhoria

`jobbot gaps` lê as avaliações guardadas pelo `jobbot score` e gera `reports/plano-de-melhoria.md`:

- **Lacunas**: os requisitos que você não atende ou atende em parte, nas vagas com score a partir de 40
  (`--min-score` muda). Peso = importância do requisito × score da vaga; "em parte" vale metade e cada vaga conta
  uma vez por lacuna. As vagas quase boas pesam porque uma lacuna fechada pode fazer a vaga passar do
  `min_score`. Requisitos que pedem a mesma coisa com outras palavras são juntados pelo Claude; o código confere
  os números que ele devolve.
- **Projetos**: para as 5 maiores lacunas, de 3 a 5 projetos de até 2 semanas, com problema, escopo, stack,
  critérios de pronto, como mostrar e a linha para o currículo **depois de pronto**, com `[N]` no lugar de cada
  número a medir. Sugestão que não fecha uma lacuna da lista ou passa de 2 semanas é descartada; número que não
  está nos seus documentos sai da linha do currículo; trecho citado como "você já fez" precisa estar nos seus
  documentos. Com `weekly_hours` no perfil, o relatório mostra as horas de cada projeto. O Claude cita as lacunas
  pelo número da lista, não pelo texto.
- **O que projeto não resolve**: local, presença, formação concluída, anos de experiência e tarefas próprias da
  vaga ficam numa lista à parte e não recebem projeto. Se ela pesa mais que as lacunas, o ajuste é na busca.
- **Cursos**: até 4, só com nome e provedor, sem link (o Claude erra links). Confira link, custo e validade.

Acompanhamento, na tabela `improvement_items` (cada mudança fica em `events`):

```bash
uv run jobbot plan list
uv run jobbot plan start 7
uv run jobbot plan scaffold 7 ~/projetos/pipeline-aws   # README, docs/decisoes.md e .gitignore; só fora deste repositório
uv run jobbot plan done 7 --link https://github.com/voce/pipeline-aws
uv run jobbot plan drop 8
```

O `plan done` mostra o `jobbot fact add` para registrar o resultado com os números reais: só então o projeto
passa a valer em currículo, cartas e mensagens. Rodar `jobbot gaps` de novo troca as sugestões não começadas;
o que está em andamento, concluído ou descartado fica. `--no-llm` só recalcula as lacunas.

## Networking

O jobbot não acessa o LinkedIn nem envia mensagens. Ele monta as buscas que você abre, escreve rascunhos que você
revisa e envia, e conta o que você registrou.

```bash
uv run jobbot outreach draft 12                 # vagas a partir do min_score; --min-score muda
uv run jobbot contact add "Nome" --company "Empresa" --relation recruiter --url <perfil>
uv run jobbot outreach draft 12 --contact 1     # rascunhos para quem vai ler (recrutador, gestor, ex-aluno...)
uv run jobbot outreach sent 1 --channel linkedin --job 12
uv run jobbot outreach replied 1
uv run jobbot outreach due                       # follow-ups vencidos e o limite da semana
uv run jobbot contact optout 1                   # não contatar mais
uv run jobbot contact delete 1                   # apaga a pessoa e o histórico dela
```

`outreach draft` gera `reports/outreach/<id>.md`:

- o motivo do score da vaga, antes de tudo: abordagem não muda local, nível nem formação;
- **quem procurar**: buscas no Google (`site:linkedin.com/in`) por recrutador, quem lidera o time (o time sai do
  título, depois do `|`), pessoas do time e ex-alunos da sua faculdade, e a busca de pessoas do LinkedIn;
- **canais oficiais**: link da vaga, página de carreiras e e-mails que a empresa publicou na vaga;
- **7 rascunhos**: e-mail para recrutador e para quem lidera o time, pedido de indicação, pedido de conversa de 15
  minutos, nota de convite, retomada e agradecimento depois da entrevista. Cada um cita um trecho literal da vaga
  e trechos literais dos seus documentos; termo ou número de fora, nota de convite com mais de 200 caracteres ou
  mensagem com mais de 150 palavras derrubam o rascunho.

Cadência, em `settings.yaml` (`outreach`): até 5 pessoas novas por semana, de segunda a domingo; follow-up depois
de 6 dias; no máximo 2 mensagens sem resposta por pessoa, e depois a pessoa fica "sem resposta". Quem respondeu
sai da cadência. `outreach sent` sempre registra o que você enviou (fica em `events`) e avisa se passou do limite;
opt-out bloqueia rascunho e registro.

**Dados de terceiros (LGPD)**: guarde só o necessário para a candidatura: nome, cargo, empresa, onde encontrou e
e-mail público ou dado pela pessoa. Nome e e-mail ficam só no banco: não vão para o Claude (que recebe só a
relação, como "recrutador(a)"), nem para os relatórios, nem para os eventos, que guardam o número do contato.
`contact delete` apaga de fato.

## Preparação para entrevista

```bash
uv run jobbot interview 12            # reports/entrevista/12.md
uv run jobbot interview 12 --no-llm   # só o que não usa o Claude
```

- **Perguntas prováveis**, técnicas e comportamentais. Cada uma cita o trecho da vaga que a motiva, diz o que uma
  boa resposta cobre e traz o seu exemplo na primeira pessoa, com os trechos dos seus documentos que o sustentam.
  O exemplo é conferido só contra os seus documentos: a tecnologia que só aparece na vaga não sustenta "eu usei".
  Sem fato que responda, o relatório diz para falar o que você sabe e como aprenderia.
- **O que a vaga pede e você não tem**, da avaliação guardada: requisito, importância, o que você tem de mais
  próximo e o item do plano de melhoria que cobre a lacuna.
- **Suas histórias** (`jobbot stories`), **perguntas para você fazer**, **pesquisa da empresa** em links públicos
  que você abre (o jobbot não visita nenhum), **como se portar** e **salário**: só onde pesquisar faixas, porque
  pretensão é decisão sua.

É treino: testes e avaliações da empresa são seus, e o jobbot não os resolve.

## Coach semanal

```bash
uv run jobbot coach                   # reports/semana-AAAA-WW.md
```

Sem o Claude, junta o que o jobbot já guarda:

- a recomendação da semana, tirada dos números e nesta ordem:
  1. muitas candidaturas sem resposta;
  2. entrevistas sem proposta;
  3. nenhuma vaga acima do mínimo (aí o gargalo é o encaixe, e a recomendação aponta a tarefa do plano);
  4. abordagens que sobram na semana;
- a divisão das suas `weekly_hours`;
- as 5 melhores vagas abertas;
- os descartes da semana por tipo;
- abordagens: limite, follow-ups vencidos, contatos sem mensagem e vagas sem contato;
- as pendências;
- a tarefa do plano;
- o ponto mais grave da auditoria do currículo;
- o funil.

Com a formatura prevista no perfil e `junior` ou `trainee` em `seniority`, aparece o calendário de trainee: os
programas que começam depois da formatura costumam abrir inscrição no ano anterior, nos meses de
`coach.trainee_months` (padrão: agosto a outubro). Confira cada programa.

`coach.weekly_day` (0 = segunda ... 6 = domingo) faz o `run-daily` gerar o relatório nesse dia e mandar o resumo
pelas notificações ligadas.

## Fontes

| Fonte | Padrão | Como |
|---|---|---|
| Greenhouse e Lever | ligadas | APIs públicas das páginas de carreira. Empresas em `boards`/`companies` ou por `jobbot company add`. |
| Workable e Recruitee | desligadas | APIs públicas das páginas de carreira. Empresas em `accounts`/`companies` ou por `jobbot company add`. Candidatura fica para você enviar. |
| Himalayas | desligada | API pública de vagas remotas, filtrada pelo país em que você mora. Termos (conferidos em 2026-12): uso pessoal permitido, citar a fonte (a descrição começa com ela), candidatar pelo link da API, descartar vagas expiradas. |
| Jooble | desligada | REST API com chave grátis (`JOOBLE_API_KEY` no `.env`), pedida em https://br.jooble.org/api/about: cada país tem a sua chave, e a de jooble.org só traz vagas dos EUA. Agrega vagas locais. Só o resumo da vaga; candidatura sua. |
| Programathor | ligada | Páginas públicas. A candidatura exige login, então fica para você enviar. |
| Gupy | desligada | Os termos de uso proíbem agregar ou copiar partes da plataforma. |
| Vagas.com | desligada | Os termos de uso proíbem reproduzir o conteúdo. |
| LinkedIn e Indeed | sem automação | Pelos alertas no seu e-mail, ou por `jobbot add`. |

Gupy e Vagas.com estão implementadas. Ligar ou não é decisão sua, depois de ler os termos.

Ficaram de fora de propósito, porque o `robots.txt` proíbe: a API do SmartRecruiters (só libera o robô do
LinkedIn), a do Ashby (Nubank; responde ao `robots.txt` com acesso negado, que o jobbot trata como proibido), a do
Eightfold (Mercado Livre), a do Remotive (`/api/*`) e a da Adzuna (`api.adzuna.com` proíbe tudo).

### Empresas-alvo

Dê a URL da página de carreiras e o jobbot descobre o sistema de vagas (ATS):

```bash
uv run jobbot company add https://carreiras.ifood.com.br/ --name iFood
# iFood: greenhouse/ifoodcarreiras monitorada; 71 vaga(s) abertas agora.
uv run jobbot company list
uv run jobbot company sync      # acrescenta as target_companies do perfil que têm careers_url
uv run jobbot company remove <id>
```

- Ele olha a própria URL (se já for do ATS) ou baixa a página, respeitando `robots.txt`, e procura links de
  Greenhouse, Lever, Workable, Recruitee, Ashby, Gupy, Eightfold, Workday, SmartRecruiters, InHire e Teamtailor.
- Se o ATS tem fonte no jobbot, ele confere que o board responde e a empresa entra no `jobbot search` seguinte,
  mesmo que a fonte esteja desligada no `settings.yaml`.
- Se não tem, a empresa fica registrada como **manual**, com o motivo: acompanhe pelos alertas do LinkedIn ou
  com `jobbot add <url>`.
- Página montada por JavaScript, sem os links no HTML, aparece como "portal próprio". Nesse caso, passe a URL do
  ATS direto, se você souber (`https://boards.greenhouse.io/<nome>`).

**LinkedIn e Indeed sem automação**, de dois jeitos:

- **Alertas por e-mail**: crie alertas de vaga no LinkedIn e no Indeed e ligue `sources.email_alerts` (precisa de
  IMAP no `.env`). O jobbot lê só os e-mails desses remetentes e registra as vagas como "para você enviar".
- **`jobbot add <url>`**: abra a vaga, copie o texto da página (Ctrl+A, Ctrl+C) e rode o comando com o link.
  O jobbot pontua e prepara carta e respostas.

As vagas que só você pode enviar aparecem no relatório com link e pacote. Depois de enviar, rode
`jobbot done <id>`. Se o acompanhamento por e-mail estiver ligado, a confirmação da empresa já registra o envio.

## Quando a candidatura para

O relatório lista cada candidatura parada e o motivo:

- **CAPTCHA ou verificação anti-bot**: envie à mão pelo link e rode `jobbot done <id>`.
- **Login**: rode `jobbot login <url>`, entre na janela do navegador e feche. A sessão fica em
  `data/browser_profile/`. Depois rode `jobbot apply --retry-blocked`.
- **Pretensão salarial**: sempre para. Responda à mão.
- **Pergunta sensível obrigatória** (CPF, PcD, raça, orientação, consentimentos...): para. Se a pergunta for
  opcional, fica em branco. Para respostas que você decidiu dar sempre, use `saved_answers` no perfil:

  ```yaml
  saved_answers:
    - match: "pessoa com deficiência"   # trecho da pergunta
      answer: "Não"
  ```

- **Pergunta que seus documentos não respondem**: para. O pacote traz o que já dá para responder.

`jobbot reject <id>` descarta uma candidatura.

## Acompanhamento

`jobbot track` faz duas coisas:

- **Portais**: visita a página das vagas enviadas e registra as encerradas.
- **E-mail** (com `tracking.email: true` e IMAP no `.env`): lê a caixa de entrada só para leitura, sem apagar
  nem marcar como lido. Associa cada e-mail a uma candidatura pela empresa no remetente ou no texto. Na dúvida
  entre duas candidaturas, avisa em vez de adivinhar.

Só e-mails do domínio da empresa ou de plataformas de recrutamento conhecidas (Gupy, Greenhouse, Lever, LinkedIn,
Indeed e outras) registram etapas. Um remetente qualquer que só cita a empresa, como uma newsletter, um recrutador
com e-mail pessoal ou um golpe, não muda nada: o e-mail aparece no relatório para você conferir.

Etapas reconhecidas: em análise, teste, vídeo, entrevista, proposta e recusa. Um e-mail só vai ao Claude se citar
a empresa de uma candidatura e falar de seleção, e vai sem e-mails e telefones. A fatura de uma empresa em que você
também é cliente, por exemplo, não sai da máquina.

Teste, vídeo, entrevista e proposta viram **pendência** com prazo e link quando o e-mail traz. Para teste, vídeo
e entrevista, o jobbot gera material de treino em `reports/prep/`. Quando terminar, rode `jobbot resolve <id>`
com o número que aparece em `jobbot status`. Uma recusa fecha as pendências daquela candidatura.

**Histórias para entrevista**: `jobbot stories` gera `reports/historias.md`, com 4 a 8 histórias no formato
STAR tiradas dos seus documentos, para perguntas comportamentais ("fale de um desafio técnico"). Cada história cita
o trecho de onde veio; a que traz número, nome ou ferramenta fora dos documentos é descartada e listada. A
reflexão, o que você aprendeu, fica para você. O material de entrevista aponta para esse arquivo.

**Resposta automática** (desligada por padrão; `auto_reply.enabled`):

- Responde só "ainda tem interesse?" e "qual sua disponibilidade?", com modelo fixo e a `availability` do perfil.
- Responde só a e-mails do domínio da própria empresa.
- Não responde mensagem longa, endereço no-reply ou qualquer mensagem que peça outra coisa (documento, link,
  salário, anexo...).
- Responde no máximo uma vez a mesma coisa por candidatura.
- Cada resposta enviada fica registrada.

**Follow-up**: candidatura enviada sem nenhuma resposta em 7 dias vira pendência com um rascunho curto em
`reports/followups/`, no idioma da vaga. O segundo vem uma semana depois de você fazer o primeiro (`jobbot resolve`).
Sem resposta depois de dois, a candidatura fica marcada "sem resposta". Qualquer e-mail da empresa fecha o
follow-up aberto. O jobbot nunca envia follow-up: você revisa e manda para quem conduz o processo. Ajuste em
`followups` no `settings.yaml`.

## Relatório e notificações

`reports/AAAA-MM-DD.md` traz:

- resumo e métricas;
- suas pendências, com prazo (marcadas ATRASADA ou URGENTE);
- o que você precisa enviar ou aprovar;
- candidaturas paradas;
- novidades nos processos;
- enviadas hoje;
- vagas novas acima do score;
- funil: quantas enviadas tiveram resposta, por fonte e por faixa de score. Com o tempo, mostra se o score e as
  fontes estão ajudando;
- erros do dia.

Para receber um resumo, ligue `notifications.telegram` ou `notifications.email` e preencha o `.env`. Para o
Telegram, crie um bot com o @BotFather e descubra seu chat id.

## Rotina diária e agendamento

`jobbot run-daily` faz busca, pontuação, candidatura no modo de `settings.yaml`, acompanhamento, relatório e
notificação. A falha de uma etapa vai para o relatório e não impede as seguintes.

Os arquivos de exemplo ficam em `src/jobbot/scheduler/`. Nada é agendado sem você ativar.

- **Windows**, no PowerShell, na pasta do projeto:

  ```powershell
  powershell -ExecutionPolicy Bypass -File src\jobbot\scheduler\register_windows_task.ps1 -Time 08:30
  ```

  Para remover, rode o mesmo comando com `-Remove`. A tarefa roda com você logado e, se o computador estiver
  desligado no horário, assim que possível. A saída vai para `data/run-daily.log`.
- **Linux (systemd)**: siga as instruções no topo de `jobbot.service` (usa `jobbot.timer`).
- **Linux ou macOS (cron)**: siga as instruções em `jobbot-daily.cron`.

## Comandos

| Comando | O que faz |
|---|---|
| `jobbot status` | Configuração, contagens e pendências |
| `jobbot search` | Busca vagas nas fontes ligadas |
| `jobbot score` | Filtra por regras e pontua com o Claude (até `max_scores_per_run` por vez) |
| `jobbot apply [--mode M] [--retry-blocked]` | Prepara e envia conforme o modo |
| `jobbot add <url>` | Registra uma vaga cujo texto você copiou |
| `jobbot company add <url> [--name N]` / `list` / `sync` / `remove <id>` | Empresas-alvo: detecta o ATS e acompanha |
| `jobbot approve <id>` / `reject <id>` | Envia ou descarta uma candidatura |
| `jobbot done <id>` | Registra uma candidatura que você enviou à mão |
| `jobbot login <url>` | Abre o navegador para você entrar em um portal |
| `jobbot track` | Acompanha e-mails e portais |
| `jobbot resolve <id>` | Fecha uma pendência |
| `jobbot report` | Gera o relatório do dia |
| `jobbot stories` | Gera suas histórias para entrevista |
| `jobbot cv audit` | Auditoria do currículo em `reports/cv-auditoria.md` |
| `jobbot fact add "<fato>" [--evidence E]` / `list` / `remove <n>` | Fatos verdadeiros que não estão no currículo |
| `jobbot presence [--no-drafts] [--no-github]` | Rascunhos de LinkedIn e checklists em `reports/presenca-online.md` |
| `jobbot gaps [--min-score N] [--no-llm]` | Lacunas das vagas avaliadas e plano em `reports/plano-de-melhoria.md` |
| `jobbot plan list` / `start` / `done <id> [--link L]` / `drop` / `scaffold <id> <pasta>` | Acompanha o plano de melhoria |
| `jobbot contact add "<nome>"` / `list` / `optout <id>` / `delete <id>` | Pessoas para networking (só no banco) |
| `jobbot outreach draft <vaga> [--contact C]` / `sent <c> --channel` / `replied <c>` / `due` | Abordagens e cadência |
| `jobbot interview <vaga> [--no-llm]` | Preparação para entrevista em `reports/entrevista/<vaga>.md` |
| `jobbot coach` | Relatório da semana em `reports/semana-AAAA-WW.md` |
| `jobbot run-daily` | Tudo em sequência |

## Auditoria

Tudo fica em `data/jobbot.db` (SQLite). O schema é versionado (`PRAGMA user_version`): ao abrir um banco
antigo, o jobbot faz uma cópia `data/jobbot.db.bak-v<versão>-<data>` e aplica as migrações em transação, sem
perder dados. Banco criado por uma versão mais nova é recusado. A tabela `events` registra cada ação: candidatura preparada, enviada,
parada, etapa detectada, resposta automática. Respostas sensíveis aparecem como `***`. A tabela `logs` guarda
erros e avisos. Para ver os envios, por exemplo:

```bash
sqlite3 data/jobbot.db "SELECT created_at, kind, payload_json FROM events WHERE kind LIKE 'application_%' ORDER BY id"
```

## Limitações conhecidas

- O envio real só foi testado contra formulários locais, nunca em um site real. Use `approval` nas primeiras
  vezes e confira as capturas em `data/applications/`.
- Muitos formulários reais pedem dados sensíveis obrigatórios e vão parar até você decidir. `saved_answers` reduz isso.
- Greenhouse e Lever têm CAPTCHA invisível. Se ele virar desafio visível, a candidatura para.
- O leitor de alertas do LinkedIn e do Indeed foi feito com e-mails de exemplo. Se um alerta real não render vagas,
  o relatório avisa, e o parser precisa de ajuste com um e-mail real.
- A classificação de e-mails por regras cobre frases comuns em português e inglês. O resto vai ao Claude.
- Workable, Recruitee e Himalayas foram testados contra respostas reais salvas em 2026-12. O Jooble só com o
  formato da documentação: em 2026-12 uma chave real de jooble.org trouxe vagas dos EUA ("developer" em New York)
  e nenhuma para buscas no Brasil, e recebeu 403 em br.jooble.org. O cadastro pede telefone; uma chave que
  funcione em br.jooble.org ainda não foi obtida nem testada. Nessas quatro fontes a candidatura é sempre manual: o preenchimento
  automático só foi testado com Greenhouse e Lever.
- A detecção de ATS lê o HTML da página. Páginas que carregam as vagas por JavaScript ou bloqueiam robôs (403)
  ficam como "portal próprio" ou dão erro.
- A auditoria do currículo foi calibrada com currículos feitos em LaTeX (pdfTeX). Em PDFs de Word ou Canva, as
  checagens de leitura valem, mas os trechos de correção são genéricos. Os ajustes de LaTeX sugeridos são práticas
  conhecidas, não testadas aqui: não há LaTeX instalado no ambiente de desenvolvimento.
- Os rascunhos de abordagem nunca foram enviados a ninguém durante o desenvolvimento. O limite de 200
  caracteres da nota de convite e o número de notas por mês da conta gratuita vêm de fontes públicas (2026-12),
  não de uma página oficial do LinkedIn. As buscas dependem do que o Google indexa.
- As lacunas dependem das avaliações do Claude (`jobbot score`): com poucas vagas avaliadas, o peso diz pouco.
  O agrupamento de requisitos parecidos e as sugestões de projeto e curso também são do Claude; o código confere
  a forma (lacuna da lista, prazo, números, trechos citados), não a qualidade da ideia.
- As perguntas de entrevista são palpites do Claude a partir da vaga, conferidos na forma (trecho da vaga,
  exemplo sustentado pelos seus documentos), nunca comparados com entrevistas reais. Os meses de trainee são um
  padrão (`coach.trainee_months`), não uma consulta aos programas. O coach só foi rodado com o banco de
  desenvolvimento, não ao longo de semanas reais.
- Os rascunhos de LinkedIn são conferidos contra os seus documentos, mas o tom e a escolha do que destacar são do
  Claude. Revise antes de usar.
- Os países e regiões reconhecidos estão em `src/jobbot/geo.py`. Um país fora da lista não é reconhecido no local
  da vaga: a vaga passa para o Claude avaliar.

## Desenvolvimento

```bash
uv run pytest                    # todos os testes (os de navegador usam o Chromium)
uv run pytest -m "not browser"   # sem navegador
```

Os testes não acessam a internet. Parsers usam fixtures em `tests/fixtures/`, e o envio real só acontece contra
formulários locais.

## Licença

[MIT](LICENSE). Algumas ideias da avaliação de vagas, do currículo adaptado, do follow-up e das histórias para
entrevista vieram do [career-ops](https://github.com/career-ops-hq/career-ops), também MIT.
