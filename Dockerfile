# --- Etape 1 : compilation de jbig2enc depuis les sources ---
# jbig2enc (sous-module de recompression JBIG2, section 2.3.1 de la spec)
# ne fait pas partie des paquets standard des distributions Debian/Ubuntu,
# contrairement a Ghostscript, Tesseract ou poppler-utils : il doit etre
# compile depuis les sources. Isole dans une etape de build dediee pour ne
# jamais laisser trainer les outils de compilation (build-essential,
# autotools) dans l'image finale.
FROM debian:12-slim AS jbig2enc-builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    autoconf \
    automake \
    libtool \
    pkg-config \
    git \
    ca-certificates \
    zlib1g-dev \
    libleptonica-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
ARG JBIG2ENC_REF=4553595aa094cad7d55c4efc9657ea31db23c742
RUN git init . \
    && git remote add origin https://github.com/agl/jbig2enc.git \
    && git fetch --depth 1 origin "$JBIG2ENC_REF" \
    && git checkout --detach FETCH_HEAD \
    && ./autogen.sh \
    && ./configure \
    && make -j"$(nproc)" \
    && make install DESTDIR=/out

# --- Etape 2 : image d'execution ---
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    libmagic1 \
    ghostscript \
    tesseract-ocr \
    tesseract-ocr-fra \
    tesseract-ocr-eng \
    unpaper \
    libleptonica-dev \
    && rm -rf /var/lib/apt/lists/*

# Binaire jbig2enc compile a l'etape precedente (make install DESTDIR=/out
# l'installe sous /out/usr/local/... , reproduit ici a l'identique).
COPY --from=jbig2enc-builder /out/usr/local /usr/local
RUN ldconfig

RUN pip install --no-cache-dir --upgrade pip setuptools

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Utilisateur non privilegie : le conteneur n'a besoin d'aucun droit root
# a l'execution (seule l'installation des paquets systeme via apt-get
# ci-dessus en necessite, deja terminee a ce stade du build). Le
# repertoire de travail temporaire est cree et cede a cet utilisateur
# avant tout montage de volume : un volume Docker monte sur un
# repertoire vide herite des permissions de ce repertoire au moment de
# sa creation initiale.
RUN useradd --create-home --uid 1000 pdfly \
    && mkdir -p /tmp/pdfly /app/data \
    && chown -R pdfly:pdfly /app /tmp/pdfly
USER pdfly

EXPOSE 8000

CMD ["gunicorn", "backend.wsgi:application", "--bind", "0.0.0.0:8000"]
