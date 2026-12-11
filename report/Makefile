# XeLaTeX is needed for the original Chinese fonts; latexmk resolves the TOC and references.
LATEXMK ?= latexmk
PYTHON ?= python3
.PHONY: all report template data clean
all: report template
report:
	$(LATEXMK) -xelatex -interaction=nonstopmode -halt-on-error -file-line-error main.tex
template:
	mkdir -p build
	$(LATEXMK) -xelatex -interaction=nonstopmode -halt-on-error -file-line-error -outdir=build template.tex
data:
	$(PYTHON) -B scripts/collect_evidence.py --suite-log qa/acceptance.log
clean:
	$(LATEXMK) -c main.tex
	$(LATEXMK) -c -outdir=build template.tex
