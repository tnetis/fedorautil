.PHONY: test test-tui tui web check-js clean

# Pruebas del núcleo, CLI y web (sin dependencias externas). La TUI se omite
# automáticamente si Textual no está instalado.
test:
	python3 -W error::RuntimeWarning -m unittest discover -s tests -t .

# Pruebas de la TUI (necesita Textual: en Fedora, python3-textual).
test-tui:
	python3 -W error::RuntimeWarning -m unittest tests.test_tui -v

tui:
	python3 -m fedorautil

web:
	python3 -m fedorautil web

check-js:
	node --check fedorautil/web/static/app.js

clean:
	rm -rf build dist *.egg-info .pytest_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
