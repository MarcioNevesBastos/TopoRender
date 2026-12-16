#!/usr/bin/env bash
set -Eeuo pipefail

# Instala Docker Engine no Ubuntu usando o repositório APT oficial da Docker.
# Também garante que o usuário informado esteja no grupo docker.
# Uso:
#   chmod +x docker-install.sh
#   ./docker-install.sh
# Opcional:
#   DOCKER_USER=nome_do_usuario ./docker-install.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "ERRO: execute este script como usuário comum com privilégios sudo, não diretamente como root."
  echo "Exemplo: ./docker-install.sh"
  exit 1
fi

if ! command -v sudo >/dev/null 2>&1; then
  echo "ERRO: sudo não encontrado. Instale/configure sudo antes de continuar."
  exit 1
fi

# Usuário que será adicionado ao grupo docker.
# SUDO_USER cobre o caso de alguém rodar via sudo; USER cobre execução normal.
TARGET_USER="${DOCKER_USER:-${SUDO_USER:-${USER}}}"

if ! id "${TARGET_USER}" >/dev/null 2>&1; then
  echo "ERRO: usuário '${TARGET_USER}' não existe."
  exit 1
fi

if [[ ! -r /etc/os-release ]]; then
  echo "ERRO: não foi possível identificar a distribuição Linux em /etc/os-release."
  exit 1
fi

. /etc/os-release

if [[ "${ID:-}" != "ubuntu" ]]; then
  echo "ERRO: este script foi preparado para Ubuntu. Detectado: ${PRETTY_NAME:-desconhecido}."
  exit 1
fi

CODENAME="${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}"
if [[ -z "${CODENAME}" ]]; then
  echo "ERRO: não foi possível identificar o codinome do Ubuntu."
  exit 1
fi

echo ">> Removendo pacotes conflitantes, se existirem..."
sudo apt-get remove -y \
  docker.io docker-compose docker-compose-v2 docker-doc podman-docker \
  containerd runc >/dev/null 2>&1 || true

echo ">> Instalando pré-requisitos..."
sudo apt-get update
sudo apt-get install -y ca-certificates curl

echo ">> Configurando chave GPG e repositório oficial da Docker..."
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF_REPO
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF_REPO

echo ">> Instalando Docker Engine, CLI, containerd, Buildx e Compose plugin..."
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

echo ">> Habilitando e iniciando o serviço Docker..."
sudo systemctl enable --now docker
sudo systemctl is-active --quiet docker

echo ">> Garantindo existência do grupo docker..."
if ! getent group docker >/dev/null 2>&1; then
  sudo groupadd docker
fi

echo ">> Garantindo que '${TARGET_USER}' está no grupo docker..."
sudo usermod -aG docker "${TARGET_USER}"

# Verificação persistente: confirma no banco de grupos do sistema, não apenas na sessão atual.
if ! getent group docker | tr ':' '\n' | tail -n 1 | tr ',' '\n' | grep -Fxq "${TARGET_USER}"; then
  echo "ERRO: falha ao adicionar '${TARGET_USER}' ao grupo docker. Verifique permissões e tente novamente."
  exit 1
fi

echo ">> Usuário '${TARGET_USER}' confirmado no grupo docker."

echo ">> Versões instaladas:"
docker --version
docker compose version

echo ">> Testando Docker com sudo..."
sudo docker run --rm hello-world >/dev/null

echo
cat <<EOF_MSG
Instalação concluída com sucesso.

IMPORTANTE:
- O usuário '${TARGET_USER}' foi adicionado e confirmado no grupo docker.
- Para usar Docker sem sudo, encerre a sessão e entre novamente.
- Alternativa imediata no terminal atual: execute 'newgrp docker' e depois teste com:
    docker run --rm hello-world

Observação de segurança:
- Membros do grupo docker têm privilégios equivalentes a root sobre o host.
EOF_MSG
