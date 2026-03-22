# 🚀 Kubernetes Resource Profiling Toolkit

**Interactive CLI tools to perfectly tune Kubernetes pod `requests` & `limits`**  
by measuring both **steady-state usage** and the dreaded **"Startup Tax"**.

![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python](https://img.shields.io/badge/python-3.8+-blue.svg)
![Kubernetes](https://img.shields.io/badge/Kubernetes-compatible-326CE5.svg)

---

## ⚠️ The Problem: The "Startup Tax"

Setting `resources.requests` and `resources.limits` in Kubernetes is notoriously difficult.

Many applications (especially JVM-based Spring Boot, large Node.js apps, Quarkus, or ML containers) have a massive **"Startup Tax"**:
- They consume **way more** CPU & memory in the first 2–5 minutes while compiling classes, loading libraries, and initializing caches.
- After that, they settle down to a tiny fraction of that usage.

**The classic Catch-22:**
1. Base `limits` on steady-state metrics → **OOMKilled** or CPU-throttled during startup.
2. Base `requests` on startup spikes → you waste huge amounts of node capacity and money forever.
3. Rely on Grafana/Prometheus alone → you often **miss the true peak** because of scrape intervals.

---

## 💡 The Solution (My Journey)

I first built `steady_state_profiler.py` to pull absolute historical peaks from Prometheus for `requests`.

**But it wasn't enough** — steady-state data completely misses the cold-start burst.

So I created `startup_profiler.py` — an interactive tool that **deliberately restarts pods**, polls `kubectl top` every few seconds, runs multiple iterations, applies safety buffers, and outputs ready-to-copy Kubernetes YAML.

**Together they give you the perfect split:**
- **`steady_state_profiler.py`** → use for **requests** (efficient scheduling)
- **`startup_profiler.py`** → use for **limits** (survive startup without OOM)

**Zero cluster installation required.**  
No RBAC, no operators, no Helm charts, no services running in the cluster — just two Python CLI scripts you run from your laptop.

---

## ✨ Features

- Fully interactive beautiful TUI
- Automatic Kubernetes context selection
- Two complementary tools in one repo
- Multiple cold-start runs with statistical variance analysis
- Confidence scoring (High / Medium / Low)
- Safety multipliers (default +30% CPU, +20% Memory)
- Clean, copy-pasteable Kubernetes YAML
- JSON export for CI/CD or analysis

---

## 📋 Prerequisites

- `kubectl` installed and configured
- Metrics Server installed in the cluster (`kubectl top` must work)
- (For steady-state tool) Prometheus accessible (usually via port-forward)
- Python 3.8+

---

## 📦 Installation
```bash
git clone https://github.com/yourusername/k8s-resource-profiling-toolkit.git
cd k8s-resource-profiling-toolkit
pip install -r requirements.txt
```

**`requirements.txt` contents:**
```text
questionary>=2.0.0
requests>=2.28.0
```

---

## 🚀 Quick Start

### Tool 1: Steady-State Peak Profiler (`steady_state_profiler.py`)
> Best for `resources.requests`
```bash
python3 steady_state_profiler.py
```

1. Select context & namespace
2. (Optional) Change Prometheus URL or lookback period
3. Output: `namespace_peaks_<ns>_<date>.json`

**Example JSON snippet:**
```json
{
  "workloads": {
    "payment-service": {
      "payment-app": {
        "peak_memory_mib": 1248.45,
        "peak_cpu_millicores": 1240.0
      }
    }
  }
}
```

---

### Tool 2: Startup Tax Profiler (`startup_profiler.py`)
> Best for `resources.limits`
```bash
python3 startup_profiler.py
```

1. Choose Mode 1 (single pod) or Mode 2 (all Deployments)
2. Runs multiple cold starts
3. Generates actionable YAML instantly

---

## 📊 How to Combine the Results (Recommended Workflow)

1. Run `steady_state_profiler.py` → set **requests**
2. Run `startup_profiler.py` → set **limits**

**Example final Deployment snippet:**
```yaml
resources:
  requests:
    cpu: "800m"      # ← from steady_state_profiler.py (steady-state)
    memory: "512Mi"
  limits:
    cpu: "1800m"     # ← from startup_profiler.py (+ buffer)
    memory: "1024Mi" # 853Mi peak * 1.2 buffer
```

---

## ⚠️ Important Safety Notes

- `startup_profiler.py` **deletes pods** to force cold starts.
- Only run in **staging / pre-production**.
- Mode 2 restarts every Deployment sequentially — expect brief downtime.
- Always confirm the final warning prompt.

---

## 🛠️ Troubleshooting

| Issue | Fix |
|-------|-----|
| No contexts found | Check `~/.kube/config` |
| `kubectl top` fails | Ensure Metrics Server is running |
| Prometheus error | `kubectl port-forward svc/prometheus 9090:9090 -n monitoring` |

---

## 🤝 Let's Connect

Created with ❤️ by **Sreenaath V.**  
If this toolkit helped you optimize your cluster and save money, I'd love to hear from you!

[![LinkedIn](https://img.shields.io/badge/LinkedIn-Sreenaath%20V-blue?logo=linkedin)](https://www.linkedin.com/in/sreenaath-v-2bb06a263/)

---

## 📜 License

MIT License — feel free to use, modify, and contribute.

> Made for platform engineers who want production-grade resource tuning without the guesswork.
