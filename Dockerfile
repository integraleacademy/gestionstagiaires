FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000

WORKDIR /opt/render/project/src

RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice \
    libreoffice-writer \
    tesseract-ocr \
    tesseract-ocr-fra \
    libseccomp2 \
    libpango-1.0-0 \
    libpangoft2-1.0-0 \
    fontconfig \
    fonts-dejavu \
    fonts-crosextra-carlito \
    fonts-crosextra-caladea \
    fonts-liberation \
    fonts-liberation2 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

# Install the EDOF browser only on the production web service.
# Render exposes its service identity as a Docker build argument. Never add
# EFP credentials as ARGs: credentials are read at runtime only.
ARG RENDER_SERVICE_ID
COPY requirements-edof-test.txt .
RUN if [ "$RENDER_SERVICE_ID" = "srv-d5oss66id0rc73avvne0" ]; then \
      pip install --no-cache-dir -r requirements-edof-test.txt && \
      python -m playwright install --with-deps --only-shell chromium && \
      rm -rf /var/lib/apt/lists/*; \
    fi

COPY . .

# Static, same-origin logo + Cassandre portrait for the CPF acknowledgement
# preview AND the real transactional email. No external image hosting needed.
RUN python scripts/build_edof_cpf_assets.py
# Installer le véritable mémoji utilisé dans les modèles d’e-mails CRM.
RUN python scripts/build_edof_crm_cassandre.py

# Reject invalid Python sources before Render tries to start this image.
RUN python -m compileall -q app.py crm_app.py

COPY static/fonts/convocations/ /usr/local/share/fonts/academy-convocations/
COPY fontconfig/99-msoffice-substitutions.conf /etc/fonts/conf.d/99-msoffice-substitutions.conf
RUN fc-cache -f && fc-match -f '%{family}\n' Calibri | head -n 1 | grep -q Carlito

RUN which libreoffice || true
RUN which soffice || true
RUN libreoffice --version || soffice --version || true

# Exercise real conversion and its isolation before a deployment can go live.
RUN python scripts/check_document_converter.py

# Validate free work-study agreements from the real Word models.
RUN python scripts/check_alternance_conventions.py

EXPOSE 10000

CMD ["gunicorn", "--config", "gunicorn.conf.py", "crm_app:app"]
