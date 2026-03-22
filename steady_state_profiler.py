import json
import re
import subprocess
import sys
from datetime import datetime

try:
    import questionary
    import requests
except ImportError as e:
    print(f"[!] Missing required dependency: {e.name}")
    print("[!] Please install dependencies by running: pip install -r requirements.txt")
    sys.exit(1)


def check_exit(val):
    """Exits gracefully if the user presses Ctrl+C during a prompt."""
    if val is None:
        print("\n[!] Exiting...")
        sys.exit(0)
    return val


def run_cmd(cmd):
    """Executes a shell command to fetch namespaces."""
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
    except subprocess.CalledProcessError:
        return None


def query_prometheus(prometheus_url, query):
    """Executes a PromQL query against the Prometheus API."""
    try:
        response = requests.get(
            f"{prometheus_url}/api/v1/query", params={"query": query}
        )
        response.raise_for_status()
        data = response.json()

        if data["status"] != "success":
            print(f"Error querying Prometheus: {data.get('error')}")
            sys.exit(1)

        return data["data"]["result"]
    except requests.exceptions.RequestException as e:
        print(f"\n[!] Failed to connect to Prometheus at {prometheus_url}")
        print("[!] Did you forget to port-forward Prometheus?")
        print(f"Details: {e}")
        sys.exit(1)


def extract_workload_name(pod_name):
    """Strips standard Kubernetes pod suffixes to find the parent workload name."""
    name = re.sub(r"-[0-9a-f]{8,10}-[a-z0-9]{5}$", "", pod_name)
    name = re.sub(r"-[a-z0-9]{5,10}$", "", name)
    name = re.sub(r"-[0-9]+$", "", name)
    return name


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


def get_interactive_inputs():
    """Triggers the interactive TUI for user configuration."""
    print("=" * 50)
    print("📊 PROMETHEUS STEADY-STATE PEAK PROFILER")
    print("=" * 50)

    active_context = select_kube_context()

    # 1. Ask for Namespace first
    namespaces = []
    ns_data = run_cmd("kubectl get ns -o json")
    if ns_data and "items" in ns_data:
        namespaces = [ns["metadata"]["name"] for ns in ns_data["items"]]

    if namespaces:
        namespace = check_exit(
            questionary.select(
                "Which namespace do you want to analyze?", choices=namespaces
            ).ask()
        )
    else:
        namespace = check_exit(questionary.text("Enter target namespace:").ask())

    if not namespace:
        sys.exit(0)

    # 2. Ask for Default vs Manual Configuration
    print("\n--- Configuration Settings ---")
    use_default = check_exit(
        questionary.confirm(
            "Use default settings? (URL: http://localhost:9090 | History: 4 days | Smoothing: 5 mins)"
        ).ask()
    )

    if use_default:
        return namespace, "http://localhost:9090", "4", "5"

    # 3. Manual Configuration Prompts
    prom_url = check_exit(
        questionary.text("Enter Prometheus URL:", default="http://localhost:9090").ask()
    )

    days = check_exit(
        questionary.text(
            "How many days of historical data should we analyze?",
            default="4",
            validate=lambda text: (
                True
                if text.isdigit() and int(text) > 0
                else "Please enter a valid positive number"
            ),
        ).ask()
    )

    smooth_time = check_exit(
        questionary.text(
            "Smoothing time in minutes (used for CPU rate calculations)?",
            default="5",
            validate=lambda text: (
                True
                if text.isdigit() and int(text) > 0
                else "Please enter a valid positive number"
            ),
        ).ask()
    )

    return namespace, prom_url, days, smooth_time


def main():
    date_str = datetime.now().strftime("%d_%b_%Y_%H-%M")

    # Fetch all inputs directly from the interactive menu
    target_ns, prom_url, days, smooth_time = get_interactive_inputs()
    output_file = f"namespace_peaks_{target_ns}_{date_str}.json"

    print("\n" + "-" * 40)
    print("✅ EXECUTION CONFIGURATION:")
    print(f"  Namespace : {target_ns}")
    print(f"  Prom URL  : {prom_url}")
    print(f"  History   : {days} days")
    print(f"  Smoothing : {smooth_time} minutes")
    print("-" * 40)

    # DYNAMIC PROMQL QUERIES
    print(f"\n[*] Fetching peak memory data for namespace '{target_ns}'...")
    mem_query = (
        f"max(max_over_time(container_memory_working_set_bytes{{"
        f'namespace="{target_ns}", container!="POD", container!=""}}'
        f"[{days}d])) by (pod, container)"
    )
    mem_results = query_prometheus(prom_url, mem_query)

    print(f"[*] Fetching peak CPU data for namespace '{target_ns}'...")
    cpu_query = (
        f"max(max_over_time(rate(container_cpu_usage_seconds_total{{"
        f'namespace="{target_ns}", container!="POD", container!=""}}'
        f"[{smooth_time}m])[{days}d:{smooth_time}m])) by (pod, container)"
    )
    cpu_results = query_prometheus(prom_url, cpu_query)

    peak_data = {
        "namespace": target_ns,
        "config": {"days": days, "smooth_time_mins": smooth_time},
        "workloads": {},
    }

    # Process Memory Results
    for result in mem_results:
        pod_name = result["metric"].get("pod", "unknown")
        container_name = result["metric"].get("container", "unknown")
        workload_name = extract_workload_name(pod_name)
        mem_mib = round(float(result["value"][1]) / (1024 * 1024), 2)

        if workload_name not in peak_data["workloads"]:
            peak_data["workloads"][workload_name] = {}
        if container_name not in peak_data["workloads"][workload_name]:
            peak_data["workloads"][workload_name][container_name] = {
                "peak_memory_mib": 0.0,
                "peak_cpu_millicores": 0.0,
            }

        current_max = peak_data["workloads"][workload_name][container_name][
            "peak_memory_mib"
        ]
        peak_data["workloads"][workload_name][container_name]["peak_memory_mib"] = max(
            current_max, mem_mib
        )

    # Process CPU Results
    for result in cpu_results:
        pod_name = result["metric"].get("pod", "unknown")
        container_name = result["metric"].get("container", "unknown")
        workload_name = extract_workload_name(pod_name)
        cpu_millicores = round(float(result["value"][1]) * 1000, 2)

        if workload_name not in peak_data["workloads"]:
            peak_data["workloads"][workload_name] = {}
        if container_name not in peak_data["workloads"][workload_name]:
            peak_data["workloads"][workload_name][container_name] = {
                "peak_memory_mib": 0.0,
                "peak_cpu_millicores": 0.0,
            }

        current_max = peak_data["workloads"][workload_name][container_name][
            "peak_cpu_millicores"
        ]
        peak_data["workloads"][workload_name][container_name]["peak_cpu_millicores"] = (
            max(current_max, cpu_millicores)
        )

    # Save to JSON
    with open(output_file, "w") as f:
        json.dump(peak_data, f, indent=4)

    print("\n" + "=" * 50)
    print(f"🎉 Success! Found {len(peak_data['workloads'])} workloads.")
    print(f"💾 Data saved to: {output_file}")
    print("=" * 50)


if __name__ == "__main__":
    main()
