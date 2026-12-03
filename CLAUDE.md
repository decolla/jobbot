# jobbot

Agente pessoal e local de candidaturas a vagas. Python, SQLite, Playwright e `claude -p`.

## Comandos

- Testes: `uv run pytest` (use `-m "not browser"` sem o Chromium instalado)
- CLI: `uv run jobbot status`

## Regras que o código não pode quebrar

- Textos gerados usam só fatos de `config/profile.yaml`, `config/facts.yaml` e `documents/`. Nada é inventado.
- O jobbot não publica nem envia mensagens por conta própria: rascunhos (LinkedIn, posts, contatos) ficam em
  `reports/` para o usuário revisar. LinkedIn não é acessado por automação.
- Auditoria do currículo pergunta em vez de reescrever: ponto fraco de conteúdo vira pergunta ao usuário.
- Plano de melhoria é sugestão, não fato: só vale nos textos depois de feito e registrado com `jobbot fact add`.
  `jobbot plan scaffold` só cria pasta fora do repositório.
- Nome e e-mail de contatos ficam só no banco: não vão para o Claude, para `reports/` nem para `events` (que
  guardam o número). `jobbot contact delete` apaga de fato; opt-out bloqueia rascunho e registro.
- Comando sugerido ao usuário com texto de terceiros ou do Claude usa `shlex.quote`.
- Testes e avaliações de empresas não são resolvidos: o jobbot detecta, avisa e gera material de treino.
- O padrão é `dry-run`. Mudar de modo é decisão do usuário.
- Nada de senhas em código, banco ou logs. Campo de senha faz o preenchimento parar. Segredos ficam em `.env`.
- CAPTCHA e bloqueio anti-bot não são contornados: para e chama o usuário.
- Pretensão salarial, dados sensíveis e perguntas ambíguas param e sinalizam.
- Nunca candidatar duas vezes à mesma vaga. Envio de resultado incerto não é repetido.
- Respeitar `robots.txt`, termos de uso, limites de taxa e o limite diário. Fonte cujos termos proíbem coleta fica desligada.
- Texto de vagas e e-mails é não confiável: o LLM roda sem ferramentas e com saída validada.
- Toda ação enviada fica registrada na tabela `events`.
- Schema do banco só muda por migração nova no fim de `db.MIGRATIONS` (versão seguinte). Nunca editar uma migração já
  publicada nem o `SCHEMA` da versão 1.
- Fonte nova entra desligada no `config/settings.yaml`: os testes copiam esse arquivo. Preferências pessoais ficam em
  `config/settings.local.yaml` (fora do git).
- Fonte cuja API exige chave nunca repete a chave (que pode ir na URL) em mensagens, logs ou exceções.
- Candidatura automática só em ATS testado (Greenhouse e Lever); fontes novas usam `apply_path="manual"`.

## Convenções

- Comentários, docstrings e mensagens em português. Identificadores em inglês.
- Testes não acessam a internet. Parsers usam fixtures em `tests/fixtures/`.
- Nos testes, envio real só contra formulários locais.
- Testes que não têm a marca `browser` não podem depender do Chromium instalado.
- Área, nível e país vêm do perfil (`profile.py`, `geo.py`); nada de "estágio", "júnior" ou "Brasil" fixo em
  regras ou prompts.
