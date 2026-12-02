"""Auditoria do currículo: leitura por ATS, conteúdo, consistência com o perfil e entre as versões."""

import json
import zipfile
from datetime import date

import pytest

from jobbot import db
from jobbot.cli import main
from jobbot.cv.audit import (CvDocument, audit, load_document, parse_sections, poppler_text, render,
                             requirement_gaps)
from jobbot.profile import Profile

TODAY = date(2026, 12, 2)

# Como o pypdf extrai um currículo feito em LaTeX: títulos partidos, palavras grudadas no negrito,
# hifenização no fim da linha. O Poppler, na segunda leitura, lê os títulos e os espaços certos.
PYPDF_TEXT = """MARIA SOUZA
+55 (11) 99999-0000⋄São Paulo, SP
maria@real.com⋄linkedin.com/in/maria⋄github.com/maria
OBJETIVO
Engenheira de Software e Especialista em Dados com experiência sólida em sistemas robustos.
EDUCAÇÃO
Bacharelado em Ciência da Computação, Universidade X Março de 2024 - Presente
COMPETÊNCIAS
LinguagensC#, Python, SQL
IdiomasPortuguês (Fluente), Inglês (Fluente), Espanhol (Avançado)
EXPERIÊNCIA
Engenheira de Dados / Desenvolvedora SoftwareNovembro de 2025 - Presente
Laboratório YSão Paulo, SP
•Pipelines: Implementou fluxos de dados em tempo real comApache
Kafka, deixando a comunicação quase duas vezes mais rápida.
•Sistema web: Arquitetou um sistema para milhares de usuários, com extração de carac-
terísticas dos dados.
PROJETOS E LIDERANÇ A
Previsão de Séries (ML):Modelo de previsão emPythonpara ativos.
CER TIFICAÇÕES
•Kafka Fundamentals: Certificação oficial.
"""
POPPLER_TEXT = (PYPDF_TEXT.replace("CER TIFICAÇÕES", "CERTIFICAÇÕES").replace("LIDERANÇ A", "LIDERANÇA")
                .replace("comApache", "com Apache").replace("LinguagensC#", "Linguagens C#")
                .replace("emPythonpara", "em Python para"))


def _profile(**over):
    data = dict(
        personal=dict(name="Maria Souza", email="maria@real.com", city="São Paulo",
                      linkedin="https://linkedin.com/in/maria", github="https://github.com/maria",
                      portfolio="https://maria.github.io"),
        objective="Vaga em dados",
        seniority=["estagio", "junior"],
        stack=["C#", "Python", "SQL", "Apache Kafka"],
        languages=["Português (nativo)", "Inglês (fluente)", "Espanhol (intermediário)"],
        education=[dict(course="Ciência da Computação", institution="Universidade X", status="cursando",
                        expected_graduation="2027-12")],
        documents=dict(resume="documents/cv.pdf"),
    )
    data.update(over)
    return Profile.model_validate(data)


def _doc(text=PYPDF_TEXT, second=POPPLER_TEXT, **over):
    fields = dict(name="cv.pdf", text=text, raw_text=text, second_text=second, pages=1, images=0,
                  links=["mailto:maria@real.com", "https://linkedin.com/in/maria", "https://github.com/maria"],
                  latex=True)
    fields.update(over)
    return CvDocument(**fields)


def _codes(findings):
    return {finding.code: finding for finding in findings}


def _audit(*documents, profile=None):
    return _codes(audit(list(documents) or [_doc()], profile or _profile(), today=TODAY))


# Leitura dos arquivos

def _pdf(path, lines, uri="", creator=""):
    """PDF mínimo de uma página, com uma linha de texto por item e um link opcional."""
    text = b" ".join(b"BT /F1 11 Tf 40 %d Td (%s) Tj ET" % (750 - 14 * i, line.encode("latin-1"))
                     for i, line in enumerate(lines))
    annots = b" /Annots [6 0 R]" if uri else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >>%s >>" % annots,
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /A << /S /URI /URI (%s) >> >>" % uri.encode(),
        b"<< /Creator (%s) >>" % creator.encode(),
    ]
    pdf, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R /Info 7 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    path.write_bytes(pdf)
    return path


def test_load_pdf_reads_text_pages_links_and_latex(tmp_path):
    path = _pdf(tmp_path / "cv.pdf", ["EXPERIENCIA", "Monitor de Algoritmos"], uri="https://github.com/maria",
                creator="LaTeX with hyperref")
    document = load_document(path, second_reader=lambda p: "segunda leitura")
    assert "Monitor de Algoritmos" in document.text
    assert (document.pages, document.links, document.latex) == (1, ["https://github.com/maria"], True)
    assert document.second_text == "segunda leitura"


def test_load_pdf_not_made_in_latex(tmp_path):
    path = _pdf(tmp_path / "cv.pdf", ["Monitor"], creator="Microsoft Word")
    assert load_document(path, second_reader=lambda p: "").latex is False


def test_load_docx_reads_links_and_images(tmp_path):
    path = tmp_path / "cv.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   "<w:body><w:p><w:r><w:t>Projeto X</w:t></w:r></w:p></w:body></w:document>")
        z.writestr("word/_rels/document.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                   'hyperlink" Target="https://github.com/maria/x" TargetMode="External"/></Relationships>')
        z.writestr("word/media/foto.png", b"png")
    document = load_document(path, second_reader=lambda p: "")
    assert (document.text, document.links, document.images, document.pages) == ("Projeto X", ["https://github.com/maria/x"], 1, None)


def test_poppler_missing_means_no_second_reading(tmp_path, monkeypatch):
    monkeypatch.setattr("jobbot.cv.audit.shutil.which", lambda name: None)
    assert poppler_text(tmp_path / "cv.pdf") == ""


# Seções

def test_sections_are_found_even_with_split_headings():
    sections = parse_sections(PYPDF_TEXT)
    assert {"summary", "education", "skills", "experience", "projects", "certifications"} <= set(sections.parts)
    assert sections.split == ["PROJETOS E LIDERANÇ A", "CER TIFICAÇÕES"]
    assert "MARIA SOUZA" in sections.parts["header"]


def test_english_split_headings():
    sections = parse_sections("EDUCA TION\nX\nCER TIFICA TIONS\nY\nPROJECTS & LEADERSHIP\nZ")
    assert {"education", "certifications", "projects"} <= set(sections.parts)
    assert sections.split == ["EDUCA TION", "CER TIFICA TIONS"]


# Leitura por ATS

def test_split_headings_only_in_pypdf_are_low_severity():
    finding = _audit()["split_headings"]
    assert finding.severity == "baixa" and "CER TIFICAÇÕES" in finding.examples


def test_split_headings_without_second_reader_are_medium():
    assert _audit(_doc(second=""))["split_headings"].severity == "media"


def test_stack_term_glued_only_in_pypdf_is_low_severity():
    finding = _audit()["glued_terms"]
    assert finding.severity == "baixa" and "Apache Kafka" in finding.examples


def test_stack_term_glued_in_both_readers_is_high():
    second = POPPLER_TEXT.replace("com Apache", "comApache")
    assert _audit(_doc(second=second))["glued_terms"].severity == "alta"


def test_stack_term_absent_from_the_resume():
    finding = _audit(profile=_profile(stack=["Python", "Go"]))["missing_stack"]
    assert finding.examples == ["Go"]


def test_hyphenation_at_line_end_with_latex_fix():
    finding = _audit()["hyphenation"]
    assert finding.examples == ["carac-/terísticas"]
    assert "hyphenat" in finding.fix


def test_accents_built_from_pieces_with_latex_fix():
    raw = PYPDF_TEXT.replace("Integração", "Integra¸c˜ao") + "\nsolu¸c˜oes h´ıbridas"
    second = POPPLER_TEXT + "\nsoluções hı́bridas"
    finding = _audit(_doc(raw_text=raw, second=second))["accents"]
    assert finding.severity == "media" and "T1" in finding.fix


def test_clean_accents_have_no_finding():
    assert "accents" not in _audit()


def test_unreadable_pdf_stops_the_text_checks():
    findings = _audit(_doc(text="", raw_text="", second=""))
    assert findings["no_text"].severity == "alta"
    assert "hyphenation" not in findings


def test_too_many_pages_and_images():
    findings = _audit(_doc(pages=3, images=2))
    assert findings["pages"].severity == "media" and findings["images"].severity == "baixa"


# Conteúdo

def test_graduation_date_missing_with_latex_line():
    finding = _audit()["graduation"]
    assert finding.severity == "alta"
    assert "dezembro de 2027" in finding.fix.lower() and "--" in finding.fix


def test_graduation_date_present_is_fine():
    text = PYPDF_TEXT.replace("Março de 2024 - Presente", "Março de 2024 - Dezembro de 2027 (previsão)")
    assert "graduation" not in _audit(_doc(text=text, second=text))


def test_language_above_profile_is_high_and_below_is_low():
    findings = audit([_doc()], _profile(), today=TODAY)
    levels = [f for f in findings if f.code == "language_level"]
    by_severity = {f.severity: f for f in levels}
    assert "Espanhol" in by_severity["alta"].detail and "Avançado" in by_severity["alta"].detail
    assert "Português" in by_severity["baixa"].detail


def test_english_resume_languages_are_compared_too():
    text = "LANGUAGES\nPortuguese (Native), English (Fluent), Spanish (Advanced)"
    levels = [f for f in audit([_doc(text=text, second=text, name="cv-en.pdf")], _profile(), today=TODAY)
              if f.code == "language_level"]
    assert [f.severity for f in levels] == ["alta"] and "Spanish" in levels[0].detail


def test_job_title_without_level_becomes_a_question():
    finding = _audit()["title_without_level"]
    assert finding.examples == ["Engenheira de Dados / Desenvolvedora Software"]
    assert finding.question


def test_job_title_with_level_is_fine():
    text = PYPDF_TEXT.replace("Engenheira de Dados / Desenvolvedora Software", "Estagiária de Engenharia de Dados ")
    assert "title_without_level" not in _audit(_doc(text=text, second=text))


def test_statements_without_numbers_become_a_question():
    finding = _audit()["no_numbers"]
    assert len(finding.examples) == 3 and finding.question
    text = PYPDF_TEXT.replace("Modelo de previsão", "Modelo com 87% de acerto")
    assert len(_audit(_doc(text=text, second=text))["no_numbers"].examples) == 2


def test_vague_quantities_ask_for_the_real_number():
    finding = _audit()["vague_numbers"]
    assert any("milhares" in example for example in finding.examples)
    assert any("duas vezes" in example for example in finding.examples)


def test_buzzwords_and_big_verbs():
    findings = _audit()
    assert "robustos" in findings["buzzwords"].examples
    assert "Arquitetou" in findings["big_verbs"].examples


def test_inflated_summary():
    finding = _audit()["inflated_summary"]
    assert "Especialista" in finding.examples and finding.question


def test_portfolio_missing_from_the_resume():
    finding = _audit()["missing_link"]
    assert "maria.github.io" in finding.detail


def test_projects_without_links():
    finding = _audit()["projects_without_links"]
    assert finding.examples == ["Previsão de Séries (ML)"]


def test_project_with_link_is_fine():
    text = PYPDF_TEXT.replace("para ativos.", "para ativos. github.com/maria/series")
    assert "projects_without_links" not in _audit(_doc(text=text, second=text))


def test_email_missing_is_high():
    text = PYPDF_TEXT.replace("maria@real.com", "")
    assert _audit(_doc(text=text, second=text))["no_email"].severity == "alta"


# Versões em português e inglês

EN_TEXT = """EXPERIENCE
Data Engineer November 2025 - Present
•Pipelines: Built real-time pipelines with Apache Kafka, doubling communication speed.
LANGUAGES
Portuguese (Native), English (Fluent), Spanish (Intermediate)
"""


def test_versions_with_different_claims():
    findings = audit([_doc(), _doc(text=EN_TEXT, second=EN_TEXT, name="cv-en.pdf")], _profile(), today=TODAY)
    finding = next(f for f in findings if f.code == "versions_differ")
    assert finding.severity == "alta"
    assert any("quase duas vezes" in e for e in finding.examples) and any("doubling" in e for e in finding.examples)


def test_versions_with_the_same_claim():
    en = EN_TEXT.replace("doubling", "almost doubling")
    findings = audit([_doc(), _doc(text=en, second=en, name="cv-en.pdf")], _profile(), today=TODAY)
    assert "versions_differ" not in {f.code for f in findings}


# Requisitos das vagas avaliadas

def test_requirement_gaps_counts_missing_and_partial_by_frequency():
    def evaluation(*reqs):
        return {"requirements": [dict(requirement=r, importance=i, basis="stated", match=m) for r, i, m in reqs]}

    gaps = requirement_gaps([
        evaluation(("AWS", "high", "missing"), ("Python", "critical", "strong")),
        evaluation(("aws", "critical", "partial"), ("Spark", "meaningful", "missing")),
        evaluation(("Spark", "preferred", "missing")),
        evaluation(("Spark", "low_signal", "missing")),
    ])
    assert [(g.requirement, g.jobs, g.importance) for g in gaps] == [("Spark", 3, "meaningful"), ("AWS", 2, "critical")]


# Relatório e comando

def test_render_lists_questions_and_severities():
    findings = audit([_doc()], _profile(), today=TODAY)
    text = render([_doc()], findings, gaps=[], today=TODAY)
    assert "# Auditoria do currículo" in text and "## Perguntas para você" in text
    assert "### Alta" in text and "jobbot fact add" in text
    assert "jobbot score" in text  # sem vagas avaliadas, diz como ter a cobertura de requisitos


def test_cv_audit_command_writes_the_report(project, capsys):
    assert main(["cv", "audit"]) == 0
    out = capsys.readouterr().out
    report = project / "reports" / "cv-auditoria.md"
    assert report.exists() and str(report) in out
    assert "# Auditoria do currículo" in report.read_text(encoding="utf-8")


def test_cv_audit_uses_scored_jobs(project, capsys):
    conn = db.connect(project / "data" / "jobbot.db")
    from jobbot.models import Job
    job = Job(title="Dev", company="A", location="", modality="remote", description="", url="https://a.io/1",
              source="lever")
    job_id, _ = db.upsert_job(conn, job)
    evaluation = {"requirements": [dict(requirement="Kubernetes", importance="high", basis="stated", match="missing")]}
    db.set_score(conn, job_id, 90, "ok", "approved", json.dumps(evaluation))
    conn.close()
    assert main(["cv", "audit"]) == 0
    assert "Kubernetes" in (project / "reports" / "cv-auditoria.md").read_text(encoding="utf-8")


def test_cv_audit_without_resume_fails(project, capsys):
    (project / "documents" / "curriculo.docx").unlink()
    assert main(["cv", "audit"]) == 1
    assert "curriculo.docx" in capsys.readouterr().err


def test_word_broken_at_line_end_is_joined_inside_a_bullet():
    text = PYPDF_TEXT.replace("•Sistema web: Arquitetou", "•Sistema web: sistemas escalá-\nveis. Arquitetou")
    assert "escaláveis" in _audit(_doc(text=text, second=text))["buzzwords"].examples


def test_hyphenation_only_in_pypdf_is_low_severity():
    second = POPPLER_TEXT.replace("carac-\nterísticas", "características")
    finding = _audit(_doc(second=second))["hyphenation"]
    assert finding.severity == "baixa" and "hyphenat" in finding.fix


def test_decomposed_accents_in_the_second_reader_count():
    second = POPPLER_TEXT + "\nRobótica e Visão"
    finding = _audit(_doc(second=second))["accents"]
    assert finding.severity == "media" and any("Robótica" in e for e in finding.examples)


def test_snippets_start_and_end_on_whole_words_inside_the_bullet():
    finding = _audit()["vague_numbers"]
    milhares = next(e for e in finding.examples if "milhares" in e)
    assert milhares.startswith("…um sistema") or milhares.startswith("…Arquitetou")
    assert "•" not in milhares


def test_same_question_in_both_versions_is_asked_once():
    en = PYPDF_TEXT.replace("milhares de usuários", "thousands of users")
    documents = [_doc(), _doc(text=en, second=en, name="cv-en.pdf")]
    text = render(documents, audit(documents, _profile(), today=TODAY), gaps=[], today=TODAY)
    questions = text.split("## Perguntas para você")[1].split("## Problemas")[0]
    assert questions.count("**Quantidades vagas**") == 1
    assert "cv.pdf" in questions and "cv-en.pdf" in questions
