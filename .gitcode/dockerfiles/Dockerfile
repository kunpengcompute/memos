# Offline builder for the CI image referenced by the pipeline
# (swr.cn-north-4.myhuaweicloud.com/cloud_boostkit/openeuler24.03_lts_sp3:MemOS_26.3.0.04).
# The pipeline pulls that tag directly and does not build this Dockerfile.
FROM swr.cn-north-4.myhuaweicloud.com/cloud_boostkit/openeuler-24.03-lts-sp3:latest

# Base tools and git (required by the checkout plugin)
RUN dnf install -y --setopt=install_weak_deps=False \
        git \
        make \
        curl \
        ca-certificates \
        python3-devel \
        python3-pip \
        ccache \
        patch \
        git \
    && dnf clean all

# pip and uv resolve via Huawei Cloud mirrors
RUN printf '[global]\nindex-url = https://repo.huaweicloud.com/repository/pypi/simple\ntimeout = 120\n' > /etc/pip.conf
RUN mkdir -p /etc/uv \
    && printf '[[index]]\nurl = "https://repo.huaweicloud.com/repository/pypi/simple"\ndefault = true\n' > /etc/uv/uv.toml

# Python build backend (poetry-core) and uv
RUN python3 -m pip install -U pip "uv>=0.5" && uv --version

# ---------------------------------------------------------------------------
# Warm up: pinned runtime deps (uv export of the lock) + test toolchain
# ---------------------------------------------------------------------------
ENV UV_PROJECT_ENVIRONMENT=/opt/memos-venv \
    UV_CACHE_DIR=/opt/uv-cache \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=600 \
    UV_HTTP_RETRIES=5 \
    UV_INDEX_URL=https://repo.huaweicloud.com/repository/pypi/simple \
    UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple

WORKDIR /opt/memos-warm-py
# Resolve runtime deps from the committed lock instead of a generated
# requirements file, so no large generated artifact is checked in.
RUN set -e \
    && git clone https://github.com/MemTensor/MemOS.git && pushd MemOS && git checkout tags/v2.0.33 \
    && cp pyproject.toml uv.lock README.md /opt/memos-warm-py/ && popd && rm -rf MemOS \
    && uv venv /opt/memos-venv \
    && UV_PROJECT_ENVIRONMENT=/opt/memos-venv uv sync --frozen --no-install-project \
        --extra tree-mem --extra mem-scheduler --extra mem-user \
        --extra mem-reader --extra pref-mem --extra skill-mem \
    && uv pip install --python /opt/memos-venv/bin/python \
        "poetry-core>=1.9" "pytest>=8.3" "pytest-asyncio>=0.23" "pytest-cov>=6.1" "pytest-xdist>=3.6" \
    && chmod -R a+rwX /opt/memos-venv /opt/uv-cache \
    && rm -rf /opt/memos-warm-py
WORKDIR /

# Toolchain self-check
RUN git --version \
    && python3 --version \
    && uv --version \
    && /opt/memos-venv/bin/python --version
