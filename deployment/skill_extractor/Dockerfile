FROM python:3.10

# Install system dependencies and tools needed for building Python packages
RUN apt-get update && apt-get install -y \
    build-essential \
    python3-dev \
    curl \
    libatlas-base-dev \
    libblas-dev \
    liblapack-dev \
    libhdf5-dev \
    libpq-dev \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Rust compiler is required for some Python packages
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
ENV PATH="/root/.cargo/bin:${PATH}"

# Upgrade pip and setuptools
RUN pip install --upgrade pip setuptools

RUN pip install esco-skill-extractor

# Create embeddings so they're stored in the image
RUN python -c "from esco_skill_extractor import SkillExtractor; SkillExtractor()"

CMD python -m esco_skill_extractor --host 0.0.0.0 --port 5000 --skill_threshold 0.6
