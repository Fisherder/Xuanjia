# Xuanjia Development Guide

This public showcase repository tracks the sanitized `develop` codebase of **Xuanjia (AISecEdu)**.

## Quick Ways to Run

1. **Zero-dependency Interactive Demo Mode** (Recommended for evaluation & UI/3D exploration):
   ```bash
   python3 demo/demo_server.py --port 8088
   ```
   Or with Docker:
   ```bash
   docker compose -f docker-compose.demo.yml up --build
   ```

2. **Full Self-Hosted Deployment** (Linux host with Docker + KVM/Kata):
   See [deployment.md](./deployment.md) and [architecture.md](./architecture.md).

## Key Documentation
- [System Architecture](./architecture.md)
- [Global Agent Architecture](./global-agent-architecture.md)
- [Intelligent Learning & Grading](./learning.md)
- [Development Standards](./development/standards.md)
- [Branching Conventions](./development/branches.md)
