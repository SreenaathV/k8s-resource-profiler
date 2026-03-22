import json
import statistics
import subprocess
import sys
import time
from datetime import datetime

try:
    import questionary
except ImportError as e:
    print(f"[!] Missing required dependency: {e.name}")
    print("[!] Please install dependencies by running: pip install -r requirements.txt")
    sys.exit(1)


# ==========================================
# HELPER FUNCTIONS
# ==========================================
def check_exit(val):
    if val is None:
        print("\n[!] Exiting...")
        sys.exit(0)
    return val


def run_cmd(cmd, quiet=True):
    try:
        result = subprocess.run(
            cmd,
            shell=True,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out = result.stdout.strip()
        if cmd.endswith("-o json"):
            return json.loads(out)
        return out
    except subprocess.CalledProcessError as e:
        if not quiet:
            print(f"[!] Error executing: {cmd}\n{e.stderr}")
        return None


def parse_cpu(cpu_str):
    if cpu_str.endswith("m"):
        return int(cpu_str[:-1])
    return int(cpu_str) * 1000


def parse_mem(mem_str):
    if mem_str.endswith("Mi"):
        return float(mem_str[:-2])
    elif mem_str.endswith("Gi"):
        return float(mem_str[:-2]) * 1024
    elif mem_str.endswith("Ki"):
        return float(mem_str[:-2]) / 1024
    return float(mem_str)


def select_kube_context():
    """Fetches and allows the user to select the Kubernetes cluster context."""

    try:
        # 1. Get current active context
        curr_cmd = subprocess.run(
            "kubectl config current-context", shell=True, capture_output=True, text=True
        )
        current_context = curr_cmd.stdout.strip()

        # 2. Get list of all contexts
        ctx_cmd = subprocess.run(
            "kubectl config get-contexts -o name",
            shell=True,
            capture_output=True,
            text=True,
        )
        contexts = [c for c in ctx_cmd.stdout.strip().split("\n") if c]

        if not contexts:
            print("[!] No Kubernetes contexts found. Please check your ~/.kube/config")
            sys.exit(1)

        # 3. Format choices (highlight the current one)
        choices = []
        for ctx in contexts:
            if ctx == current_context:
                choices.append(f"{ctx} (Current)")
            else:
                choices.append(ctx)

        # 4. Prompt user
        selected = check_exit(
            questionary.select(
                "Select Kubernetes context to use:", choices=choices
            ).ask()
        )

        # 5. Switch context if necessary
        selected_context = selected.replace(" (Current)", "")

        if selected_context != current_context:
            print(f"[*] Switching active context to '{selected_context}'...")
            subprocess.run(
                f"kubectl config use-context {selected_context}",
                shell=True,
                check=True,
                capture_output=True,
            )
        else:
            print(f"[*] Using current context: '{selected_context}'")

        return selected_context

    except subprocess.CalledProcessError as e:
        print(f"[!] Error interacting with kubeconfig: {e}")
        sys.exit(1)


# ==========================================
# INTERACTIVE TUI
# ==========================================
def get_interactive_inputs():
    print("=" * 50)
    print("🚀 KUBERNETES STARTUP TAX PROFILER")
    print("=" * 50)

    active_context = select_kube_context()

    namespaces = []
    ns_data = run_cmd("kubectl get ns -o json")
    if ns_data and "items" in ns_data:
        namespaces = [ns["metadata"]["name"] for ns in ns_data["items"]]

    target_ns = (
        check_exit(
            questionary.select(
                "Which namespace do you want to profile?", choices=namespaces
            ).ask()
        )
        if namespaces
        else check_exit(questionary.text("Enter target namespace:").ask())
    )
    if not target_ns:
        sys.exit(0)

    mode = check_exit(
        questionary.select(
            "Select Profiling Mode:",
            choices=[
                "Mode 1: Profile a SINGLE specific pod",
                "Mode 2: Profile ALL Deployments in the namespace one by one",
            ],
        ).ask()
    )

    print("\n--- Configuration Settings ---")
    use_default = check_exit(
        questionary.confirm(
            "Use default settings? (Runs: 3 | Duration: 3m | CPU Buffer: 1.3x | Mem Buffer: 1.2x)"
        ).ask()
    )

    if use_default:
        return target_ns, mode, "3", "3", "5", 1.3, 1.2

    num_runs = check_exit(
        questionary.text(
            "How many profiling iterations per app?",
            default="3",
            validate=lambda t: (
                True if t.isdigit() and int(t) > 0 else "Enter a positive integer"
            ),
        ).ask()
    )
    duration = check_exit(
        questionary.text(
            "How many minutes should we monitor each startup?",
            default="3",
            validate=lambda t: (
                True if t.replace(".", "", 1).isdigit() else "Enter a valid number"
            ),
        ).ask()
    )
    interval = check_exit(
        questionary.text(
            "How many seconds between metric polls?",
            default="5",
            validate=lambda t: True if t.isdigit() else "Enter a valid integer",
        ).ask()
    )

    cpu_buffer = check_exit(
        questionary.text(
            "CPU Safety Multiplier (e.g. 1.3 for +30%):",
            default="1.3",
            validate=lambda t: (
                True if t.replace(".", "", 1).isdigit() else "Enter a valid multiplier"
            ),
        ).ask()
    )
    mem_buffer = check_exit(
        questionary.text(
            "Memory Safety Multiplier (e.g. 1.2 for +20%):",
            default="1.2",
            validate=lambda t: (
                True if t.replace(".", "", 1).isdigit() else "Enter a valid multiplier"
            ),
        ).ask()
    )

    return (
        target_ns,
        mode,
        num_runs,
        duration,
        interval,
        float(cpu_buffer),
        float(mem_buffer),
    )


# ==========================================
# CORE PROFILING LOGIC (Single Run)
# ==========================================
def profile_pod(pod_name, namespace, duration_mins, interval_secs):
    pod_info = run_cmd(f"kubectl get pod {pod_name} -n {namespace} -o json")
    if not pod_info:
        return None

    labels = pod_info["metadata"].get("labels", {})
    label_selector = ",".join(
        [
            f"{k}={v}"
            for k, v in labels.items()
            if k not in ["pod-template-hash", "controller-revision-hash"]
        ]
    )

    print(f"  [*] Deleting pod '{pod_name}' to force cold start...")
    del_result = subprocess.run(
        f"kubectl delete pod {pod_name} -n {namespace}", shell=True, capture_output=True
    )
    if del_result.returncode != 0:
        print(
            f"\n  [!] Failed to delete pod. kubectl error: {del_result.stderr.decode('utf-8').strip()}"
        )
        return None

    new_pod = None
    for _ in range(150):
        pods_info = run_cmd(
            f"kubectl get pods -n {namespace} -l {label_selector} --sort-by=.metadata.creationTimestamp -o json",
            quiet=True,
        )
        if pods_info and len(pods_info.get("items", [])) > 0:
            latest_pod_data = pods_info["items"][-1]
            latest_pod = latest_pod_data["metadata"]["name"]

            if latest_pod != pod_name:
                phase = latest_pod_data.get("status", {}).get("phase", "Unknown")
                statuses = latest_pod_data.get("status", {}).get(
                    "containerStatuses", []
                ) + latest_pod_data.get("status", {}).get("initContainerStatuses", [])

                for status in statuses:
                    waiting_reason = (
                        status.get("state", {}).get("waiting", {}).get("reason", "")
                    )
                    if waiting_reason in [
                        "CrashLoopBackOff",
                        "ImagePullBackOff",
                        "ErrImagePull",
                        "CreateContainerConfigError",
                    ]:
                        print(
                            f"\n  [!] Pod {latest_pod} crashed ({waiting_reason}). Aborting run."
                        )
                        return None

                if phase == "Running":
                    new_pod = latest_pod
                    break
        time.sleep(2)

    if not new_pod:
        print("\n  [!] Timed out waiting for pod to start. Skipping.")
        return None

    print(f"  [*] Pod {new_pod} is Running. Profiling for {duration_mins} mins...")

    end_time = time.time() + (float(duration_mins) * 60)
    container_peaks = {}
    consecutive_errors = 0

    while time.time() < end_time:
        metrics = run_cmd(
            f"kubectl top pod {new_pod} -n {namespace} --containers --no-headers",
            quiet=True,
        )
        if metrics:
            consecutive_errors = 0
            lines = metrics.strip().split("\n")
            display_str = f"    -> [{datetime.now().strftime('%H:%M:%S')}] "

            for line in lines:
                parts = line.split()
                if len(parts) >= 4:
                    c_name = parts[1]
                    current_cpu = parse_cpu(parts[2])
                    current_mem = parse_mem(parts[3])

                    if c_name not in container_peaks:
                        container_peaks[c_name] = {"peak_cpu": 0, "peak_mem": 0.0}
                    container_peaks[c_name]["peak_cpu"] = max(
                        container_peaks[c_name]["peak_cpu"], current_cpu
                    )
                    container_peaks[c_name]["peak_mem"] = max(
                        container_peaks[c_name]["peak_mem"], current_mem
                    )
                    display_str += (
                        f"{c_name} (CPU:{current_cpu}m Mem:{current_mem:.1f}Mi) | "
                    )

            print(f"{display_str}\033[K", end="\r", flush=True)
        else:
            consecutive_errors += 1
            print(
                f"    -> [{datetime.now().strftime('%H:%M:%S')}] Waiting for metrics...\033[K",
                end="\r",
                flush=True,
            )
            if consecutive_errors > 15:
                print(f"\n  [!] Lost connection to metrics. Pod may have crashed.")
                break
        time.sleep(int(interval_secs))

    print(f"\n  [*] Finished profiling {new_pod}.")
    return {"pod_name": new_pod, "containers": container_peaks}


# ==========================================
# MULTI-RUN AGGREGATOR & YAML GENERATOR
# ==========================================
def multi_run_profile(
    target_pod, namespace, duration_mins, interval_secs, num_runs, cpu_buf, mem_buf
):
    container_runs = {}
    current_pod_target = target_pod

    for run in range(1, int(num_runs) + 1):
        print(
            f"\n=== Run {run}/{num_runs} for workload (Targeting: {current_pod_target}) ==="
        )
        data = profile_pod(current_pod_target, namespace, duration_mins, interval_secs)
        if not data:
            print(f"[!] Run {run} failed. Aborting full profile for this workload.")
            return None

        for c_name, peaks in data["containers"].items():
            if c_name not in container_runs:
                container_runs[c_name] = {"cpu": [], "mem": []}
            container_runs[c_name]["cpu"].append(peaks["peak_cpu"])
            container_runs[c_name]["mem"].append(peaks["peak_mem"])

        current_pod_target = data["pod_name"]

    recommendations = {}
    yaml_output = f"\n# Generated by k8s-startup-tax-profiler\n"
    yaml_output += f"# Workload (Last Pod): {current_pod_target}\n"
    yaml_output += f"# Profiling Runs: {num_runs}\n"
    yaml_output += f"containers:\n"

    for c_name, metrics in container_runs.items():
        cpu_peaks = metrics["cpu"]
        mem_peaks = metrics["mem"]

        max_cpu = max(cpu_peaks)
        max_mem = max(mem_peaks)

        cpu_limit = int(max_cpu * cpu_buf)
        mem_limit = int(max_mem * mem_buf)

        cpu_variance = (
            statistics.pstdev(cpu_peaks) / max_cpu
            if len(cpu_peaks) > 1 and max_cpu > 0
            else 0.0
        )

        if cpu_variance < 0.10:
            confidence = "High"
        elif cpu_variance < 0.30:
            confidence = "Medium (Variance detected)"
        else:
            confidence = "Low (Highly unstable startup)"

        recommendations[c_name] = {
            "max_cpu_m": max_cpu,
            "max_mem_Mi": max_mem,
            "rec_limit_cpu_m": cpu_limit,
            "rec_limit_mem_Mi": mem_limit,
            "confidence": confidence,
            "raw_cpu_runs": cpu_peaks,
            "raw_mem_runs": mem_peaks,
        }

        # K8s Compliant YAML Structure
        yaml_output += f"- name: {c_name}\n"
        yaml_output += f"  # Confidence: {confidence}\n"
        yaml_output += f"  resources:\n"
        yaml_output += f"    requests:\n"
        yaml_output += f"      cpu: # TODO: insert steady-state requests here\n"
        yaml_output += f"      memory: # TODO: insert steady-state requests here\n"
        yaml_output += f"    limits:\n"
        yaml_output += (
            f"      cpu: {cpu_limit}m      # {max_cpu}m peak * {cpu_buf} buffer\n"
        )
        yaml_output += (
            f"      memory: {mem_limit}Mi    # {max_mem}Mi peak * {mem_buf} buffer\n"
        )

    print("\n" + "=" * 50)
    print("✅ ACTIONABLE YAML GENERATED:")
    print("=" * 50)
    print(yaml_output)

    return {
        "final_pod": current_pod_target,
        "containers": recommendations,
        "yaml": yaml_output,
    }


# ==========================================
# MAIN EXECUTION
# ==========================================
def main():
    target_ns, mode, num_runs, duration, interval, cpu_buf, mem_buf = (
        get_interactive_inputs()
    )

    print("\n" + "!" * 55)
    print("⚠️  CRITICAL WARNING ⚠️".center(55))
    print("This tool will DELETE pods to simulate cold starts.")
    print("It is strongly recommended to run this ONLY in")
    print("staging/pre-production environments.")
    print("This WILL cause temporary service disruption.")
    if "Mode 2" in mode:
        print("\n🔥 MODE 2 ALERT: You are about to sequentially")
        print("   restart ALL deployments in this namespace! 🔥")
    print("!" * 55 + "\n")

    if not check_exit(
        questionary.confirm("Do you understand the risks and wish to proceed?").ask()
    ):
        print("Aborted.")
        sys.exit(0)

    date_str = datetime.now().strftime("%d_%b_%Y_%H-%M")
    results = {
        "namespace": target_ns,
        "date": date_str,
        "runs_per_app": int(num_runs),
        "profiles": [],
    }

    if "Mode 1" in mode:
        pods_data = run_cmd(f"kubectl get pods -n {target_ns} -o json")
        pods = [p["metadata"]["name"] for p in pods_data.get("items", [])]
        if not pods:
            print("[!] No pods found in this namespace.")
            sys.exit(0)

        target_pod = check_exit(
            questionary.select(
                "Which pod do you want to profile?", choices=pods, use_indicator=True
            ).ask()
        )
        data = multi_run_profile(
            target_pod, target_ns, duration, interval, num_runs, cpu_buf, mem_buf
        )
        if data:
            results["profiles"].append(data)

    elif "Mode 2" in mode:
        deploy_data = run_cmd(f"kubectl get deployments -n {target_ns} -o json")
        deployments = [d["metadata"]["name"] for d in deploy_data.get("items", [])]

        for deploy in deployments:
            labels_json = run_cmd(
                f"kubectl get deployment {deploy} -n {target_ns} -o jsonpath='{{.spec.selector.matchLabels}}'"
            )
            if labels_json:
                selector = ",".join(
                    [f"{k}={v}" for k, v in json.loads(labels_json).items()]
                )
                pods_str = run_cmd(
                    f"kubectl get pods -n {target_ns} -l {selector} -o jsonpath='{{.items[0].metadata.name}}'",
                    quiet=True,
                )

                if pods_str:
                    target_pod = pods_str.split()[0]
                    data = multi_run_profile(
                        target_pod,
                        target_ns,
                        duration,
                        interval,
                        num_runs,
                        cpu_buf,
                        mem_buf,
                    )
                    if data:
                        data["parent_deployment"] = deploy
                        results["profiles"].append(data)

    output_file = f"startup_metrics_{target_ns}_{date_str}.json"
    if results["profiles"]:
        with open(output_file, "w") as f:
            json.dump(results, f, indent=4)
        print(f"\n🎉 PROFILING COMPLETE! Full JSON dataset saved to: {output_file}")


if __name__ == "__main__":
    main()
