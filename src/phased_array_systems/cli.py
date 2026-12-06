"""Command-line interface for phased-array-systems."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Literal, cast

from phased_array_systems import __version__


def create_parser() -> argparse.ArgumentParser:
    """Create the argument parser."""
    parser = argparse.ArgumentParser(
        prog="pasys",
        description="Phased array system design and trade study tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  pasys run config.yaml              Run single-case evaluation
  pasys doe config.yaml -n 100       Run DOE with 100 samples
  pasys report results.parquet       Generate HTML report
  pasys pareto results.parquet -x cost_usd -y eirp_dbw
        """,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # pasys run <config>
    run_parser = subparsers.add_parser("run", help="Run single-case evaluation")
    run_parser.add_argument("config", type=Path, help="Config file (YAML/JSON)")
    run_parser.add_argument("-o", "--output", type=Path, help="Output file")
    run_parser.add_argument(
        "--format",
        choices=["json", "yaml", "table"],
        default="table",
        help="Output format (default: table)",
    )

    # pasys doe <config>
    doe_parser = subparsers.add_parser("doe", help="Run DOE batch study")
    doe_parser.add_argument("config", type=Path, help="Config file (YAML/JSON)")
    doe_parser.add_argument("-o", "--output", type=Path, help="Output directory")
    doe_parser.add_argument("-n", "--samples", type=int, default=50, help="Number of DOE samples")
    doe_parser.add_argument(
        "--method",
        choices=["lhs", "random", "grid"],
        default="lhs",
        help="Sampling method (default: lhs)",
    )
    doe_parser.add_argument("--seed", type=int, default=42, help="Random seed")
    doe_parser.add_argument("-j", "--workers", type=int, default=1, help="Parallel workers")
    doe_parser.add_argument(
        "--cache",
        type=Path,
        default=None,
        help="Checkpoint file (parquet); partial results saved every 10 cases",
    )
    doe_parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from the --cache file, skipping completed cases",
    )

    # pasys report <results>
    report_parser = subparsers.add_parser("report", help="Generate report from results")
    report_parser.add_argument("results", type=Path, help="Results file (parquet/csv)")
    report_parser.add_argument("-o", "--output", type=Path, help="Output file")
    report_parser.add_argument(
        "--format",
        choices=["html", "markdown", "md"],
        default="html",
        help="Report format (default: html)",
    )
    report_parser.add_argument("--title", type=str, help="Report title")

    # pasys sensitivity <config>
    sens_parser = subparsers.add_parser("sensitivity", help="Run OAT sensitivity analysis")
    sens_parser.add_argument("config", type=Path, help="Config file (YAML/JSON)")
    sens_parser.add_argument("-o", "--output", type=Path, help="Output file (CSV/Parquet)")
    sens_parser.add_argument("-n", "--steps", type=int, default=5, help="Steps per parameter")
    sens_parser.add_argument(
        "--sens-method",
        choices=["oat", "sobol"],
        default="oat",
        help="oat (one-at-a-time sweeps) or sobol (global indices; needs [mdao] extra)",
    )
    sens_parser.add_argument(
        "--samples", type=int, default=256, help="Sobol base sample count (sobol only)"
    )
    sens_parser.add_argument("--plot", action="store_true", help="Generate tornado plots")
    sens_parser.add_argument("--metric", type=str, default="g_peak_db", help="Metric for plot")

    # pasys optimize <config>
    opt_parser = subparsers.add_parser("optimize", help="Optimize a design")
    opt_parser.add_argument("config", type=Path, help="Config file (YAML/JSON)")
    opt_parser.add_argument("--objective", required=True, help="Metric to optimize")
    opt_parser.add_argument(
        "--sense",
        choices=["maximize", "minimize"],
        default="maximize",
        help="Optimization direction (default: maximize)",
    )
    opt_parser.add_argument(
        "--method",
        choices=["de", "da", "minimize", "nsga2"],
        default="de",
        help=(
            "Solver: de (differential_evolution), da (dual_annealing), "
            "minimize (L-BFGS-B), nsga2 (multi-objective Pareto; needs [mdao] extra)"
        ),
    )
    opt_parser.add_argument(
        "--objective2",
        default=None,
        help="Second objective for nsga2, as metric:sense (e.g. cost_usd:minimize)",
    )
    opt_parser.add_argument("--max-iter", type=int, default=200, help="Maximum iterations")
    opt_parser.add_argument(
        "--generations", type=int, default=100, help="NSGA-II generations (nsga2 only)"
    )
    opt_parser.add_argument(
        "--population", type=int, default=50, help="NSGA-II population size (nsga2 only)"
    )
    opt_parser.add_argument("--seed", type=int, default=42, help="Random seed")
    opt_parser.add_argument(
        "-o", "--output", type=Path, help="Save result (JSON; parquet for nsga2)"
    )

    # pasys pareto <results>
    pareto_parser = subparsers.add_parser("pareto", help="Extract Pareto frontier")
    pareto_parser.add_argument("results", type=Path, help="Results file")
    pareto_parser.add_argument("-x", required=True, help="X-axis metric (minimize)")
    pareto_parser.add_argument("-y", required=True, help="Y-axis metric (maximize)")
    pareto_parser.add_argument("-o", "--output", type=Path, help="Output file")
    pareto_parser.add_argument("--plot", action="store_true", help="Generate plot")

    return parser


def print_metrics_table(metrics: dict[str, Any], title: str = "Metrics") -> None:
    """Print metrics as a formatted table."""
    print(f"\n{title}")
    print("=" * 60)

    # Group metrics by prefix
    groups: dict[str, list[tuple[str, Any]]] = {}
    for key, value in sorted(metrics.items()):
        if key.startswith("meta."):
            group = "Metadata"
        elif key.startswith("verification."):
            group = "Verification"
        elif key in (
            "g_peak_db",
            "beamwidth_az_deg",
            "beamwidth_el_deg",
            "sll_db",
            "directivity_db",
            "taper_type",
            "taper_loss_db",
            "grating_lobe_risk",
            "scan_loss_db",
            "n_elements",
        ):
            group = "Antenna"
        elif key in ("eirp_dbw", "path_loss_db", "snr_rx_db", "link_margin_db", "rx_power_dbw"):
            group = "Link Budget"
        elif key in (
            "atmospheric_loss_computed_db",
            "rain_loss_computed_db",
            "fspl_db",
        ):
            group = "Propagation"
        elif key in (
            "snr_single_pulse_db",
            "snr_integrated_db",
            "snr_margin_db",
            "detection_range_m",
        ):
            group = "Radar"
        elif key in (
            "cascade_nf_db",
            "cascade_gain_db",
            "cascade_iip3_dbm",
            "cascade_oip3_dbm",
            "cascade_ip1db_dbm",
            "cascade_op1db_dbm",
            "cascade_sfdr_db",
            "cascade_mds_dbm",
        ):
            group = "RF Cascade"
        elif key in (
            "trm_mtbf_hours",
            "array_mtbf_hours",
            "expected_failed_elements",
            "array_availability",
            "max_failures_for_spec",
            "prob_meeting_spec",
        ):
            group = "Reliability"
        elif key in (
            "adc_enob",
            "adc_snr_db",
            "adc_sample_rate_hz",
            "bf_data_rate_gbps",
            "bf_compute_gops",
            "processing_margin_db",
            "fpga_utilization_pct",
        ):
            group = "Digital"
        elif key in ("cost_usd", "recurring_cost_usd", "total_cost_usd"):
            group = "Cost"
        elif key in ("rf_power_w", "dc_power_w", "prime_power_w"):
            group = "Power"
        else:
            group = "Other"

        if group not in groups:
            groups[group] = []
        groups[group].append((key, value))

    # Print each group
    for group_name, items in groups.items():
        print(f"\n{group_name}:")
        for key, value in items:
            if isinstance(value, float):
                if abs(value) > 1000:
                    print(f"  {key}: {value:,.1f}")
                else:
                    print(f"  {key}: {value:.4f}")
            else:
                print(f"  {key}: {value}")


def cmd_run(args: argparse.Namespace) -> int:
    """Execute single-case evaluation."""
    from phased_array_systems.evaluate import evaluate_config
    from phased_array_systems.io import load_config

    if not args.config.exists():
        print(f"Error: Config file not found: {args.config}", file=sys.stderr)
        return 1

    try:
        config = load_config(args.config)
        metrics = evaluate_config(config)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if args.format == "table":
        print_metrics_table(metrics, f"Results for {args.config.name}")
    elif args.format == "json":
        # Convert non-serializable values
        safe_metrics = {
            k: (v if not isinstance(v, float) or v == v else None) for k, v in metrics.items()
        }
        print(json.dumps(safe_metrics, indent=2))
    elif args.format == "yaml":
        import yaml

        print(yaml.dump(dict(metrics), default_flow_style=False))

    if args.output:
        with open(args.output, "w") as f:
            json.dump(metrics, f, indent=2)
        print(f"\nSaved to: {args.output}")

    return 0


def cmd_doe(args: argparse.Namespace) -> int:
    """Execute DOE batch study."""
    from phased_array_systems.io import export_results, load_config
    from phased_array_systems.trades import (
        BatchRunner,
        DesignSpace,
        generate_doe,
    )

    if not args.config.exists():
        print(f"Error: Config file not found: {args.config}", file=sys.stderr)
        return 1

    try:
        config = load_config(args.config)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        return 1

    # Get scenario and requirements
    scenario = config.get_scenario()
    requirements = config.get_requirement_set()

    if scenario is None:
        print("Error: Config must define a scenario", file=sys.stderr)
        return 1

    # Build design space from config
    doe_config = config.doe
    if doe_config is None or not doe_config.variables:
        print("Error: Config must define a doe section with variables for DOE", file=sys.stderr)
        return 1

    # Create design space
    design_space = DesignSpace(name=config.name or "DOE")
    for var in doe_config.variables:
        design_space.add_variable(
            var.name,
            type=var.type,
            low=var.low,
            high=var.high,
            values=var.values,
        )

    # Use DOE config defaults, with CLI args overriding
    method = args.method if args.method != "lhs" else (doe_config.method or "lhs")
    n_samples = args.samples if args.samples != 50 else (doe_config.n_samples or 50)
    seed = args.seed if args.seed != 42 else (doe_config.seed or 42)

    print(f"Design Space: {design_space.n_dims} variables")
    print(f"Generating {n_samples} samples using {method}...")

    # Generate DOE
    doe = generate_doe(design_space, method=method, n_samples=n_samples, seed=seed)

    # Run batch
    print("Running batch evaluation...")
    runner = BatchRunner(scenario, requirements)

    def progress(completed: int, total: int) -> None:
        pct = completed / total * 100
        if completed % max(1, total // 10) == 0 or completed == total:
            print(f"  Progress: {completed}/{total} ({pct:.0f}%)")

    cache_path = getattr(args, "cache", None)
    resume = getattr(args, "resume", False)
    if resume and cache_path is None:
        print("Error: --resume requires --cache PATH", file=sys.stderr)
        return 1
    if cache_path is not None and not resume and cache_path.exists():
        # Fresh run: don't silently resume from a stale checkpoint
        cache_path.unlink()

    results = runner.run(
        doe, n_workers=args.workers, cache_path=cache_path, progress_callback=progress
    )

    # Summary
    n_total = len(results)
    n_feasible: int | str
    if "verification.passes" in results.columns:
        n_feasible = int((results["verification.passes"] == 1.0).sum())
    else:
        n_feasible = "N/A"

    print(f"\nCompleted: {n_total} cases")
    if isinstance(n_feasible, int):
        print(f"Feasible: {n_feasible} ({n_feasible / n_total * 100:.1f}%)")
    else:
        print(f"Feasible: {n_feasible}")

    # Export
    output_dir = args.output or Path("./results")
    output_dir.mkdir(parents=True, exist_ok=True)

    export_results(results, output_dir / "results.parquet")
    print(f"\nResults saved to: {output_dir / 'results.parquet'}")

    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Generate report from results."""
    import pandas as pd

    from phased_array_systems.reports import HTMLReport, MarkdownReport, ReportConfig

    if not args.results.exists():
        print(f"Error: Results file not found: {args.results}", file=sys.stderr)
        return 1

    # Load results
    if args.results.suffix == ".parquet":
        results = pd.read_parquet(args.results)
    elif args.results.suffix == ".csv":
        results = pd.read_csv(args.results)
    else:
        print(f"Error: Unsupported format: {args.results.suffix}", file=sys.stderr)
        return 1

    # Configure report
    config = ReportConfig(
        title=args.title or f"Trade Study Report: {args.results.stem}",
    )

    # Generate report
    fmt = args.format if args.format != "md" else "markdown"
    generator: HTMLReport | MarkdownReport
    if fmt == "html":
        generator = HTMLReport(config)
        ext = ".html"
    else:
        generator = MarkdownReport(config)
        ext = ".md"

    content = generator.generate(results)

    # Output
    output_path = args.output or args.results.with_suffix(ext)
    generator.save(content, output_path)
    print(f"Report saved to: {output_path}")

    return 0


def cmd_pareto(args: argparse.Namespace) -> int:
    """Extract and display Pareto frontier."""
    import pandas as pd

    from phased_array_systems.io import export_results
    from phased_array_systems.trades import extract_pareto, rank_pareto

    if not args.results.exists():
        print(f"Error: Results file not found: {args.results}", file=sys.stderr)
        return 1

    # Load results
    if args.results.suffix == ".parquet":
        results = pd.read_parquet(args.results)
    elif args.results.suffix == ".csv":
        results = pd.read_csv(args.results)
    else:
        print(f"Error: Unsupported format: {args.results.suffix}", file=sys.stderr)
        return 1

    # Check columns exist
    if args.x not in results.columns:
        print(f"Error: Column '{args.x}' not found in results", file=sys.stderr)
        return 1
    if args.y not in results.columns:
        print(f"Error: Column '{args.y}' not found in results", file=sys.stderr)
        return 1

    # Extract Pareto
    objectives: list[tuple[str, Literal["minimize", "maximize"]]] = [
        (str(args.x), "minimize"),
        (str(args.y), "maximize"),
    ]

    pareto = extract_pareto(results, objectives)
    ranked = rank_pareto(pareto, objectives)

    print(f"\nPareto Frontier: {len(pareto)} designs")
    print("=" * 70)

    # Show top designs
    for i, (_, row) in enumerate(ranked.head(10).iterrows()):
        case_id = row.get("case_id", f"row_{i}")
        print(f"  {case_id}: {args.x}={row[args.x]:.2f}, {args.y}={row[args.y]:.2f}")

    # Save if requested
    if args.output:
        export_results(ranked, args.output)
        print(f"\nPareto front saved to: {args.output}")

    # Plot if requested
    if args.plot:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, ax = plt.subplots(figsize=(10, 7))
        ax.scatter(results[args.x], results[args.y], alpha=0.5, label="All designs")
        ax.scatter(pareto[args.x], pareto[args.y], c="red", s=100, label="Pareto optimal")

        sorted_pareto = pareto.sort_values(args.x)
        ax.plot(sorted_pareto[args.x], sorted_pareto[args.y], "r--", alpha=0.5)

        ax.set_xlabel(args.x)
        ax.set_ylabel(args.y)
        ax.set_title(f"Pareto Frontier: {args.x} vs {args.y}")
        ax.legend()
        ax.grid(True, alpha=0.3)

        plot_path = args.output.with_suffix(".png") if args.output else Path("pareto_plot.png")
        fig.savefig(plot_path, dpi=150, bbox_inches="tight")
        print(f"Plot saved to: {plot_path}")
        plt.close()

    return 0


def cmd_optimize(args: argparse.Namespace) -> int:
    """Execute design optimization."""
    from phased_array_systems.io import load_config
    from phased_array_systems.trades import DesignSpace, optimize_design

    if not args.config.exists():
        print(f"Error: Config file not found: {args.config}", file=sys.stderr)
        return 1

    try:
        config = load_config(args.config)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        return 1

    scenario = config.get_scenario()
    requirements = config.get_requirement_set()

    if scenario is None:
        print("Error: Config must define a scenario", file=sys.stderr)
        return 1

    doe_config = config.doe
    if doe_config is None or not doe_config.variables:
        print("Error: Config must define a doe section with variables", file=sys.stderr)
        return 1

    # Build design space
    design_space = DesignSpace(name=config.name or "Optimize")
    for var in doe_config.variables:
        design_space.add_variable(
            var.name,
            type=var.type,
            low=var.low,
            high=var.high,
            values=var.values,
        )

    if args.method == "nsga2":
        return _cmd_optimize_nsga2(args, design_space, scenario, requirements)

    # Map CLI method shorthand to full name
    method_map = {
        "de": "differential_evolution",
        "da": "dual_annealing",
        "minimize": "minimize",
    }
    method = method_map[args.method]

    objectives = [(args.objective, args.sense)]

    print(f"Optimizing: {args.sense} {args.objective}")
    print(f"Method: {method}, max_iter: {args.max_iter}, seed: {args.seed}")
    print(f"Design space: {design_space.n_dims} variables")

    try:
        result = optimize_design(
            design_space=design_space,
            scenario=scenario,
            objectives=objectives,
            requirements=requirements,
            method=cast(Literal["differential_evolution", "dual_annealing", "minimize"], method),
            seed=args.seed,
            max_iter=args.max_iter,
        )
    except Exception as e:
        print(f"Error during optimization: {e}", file=sys.stderr)
        return 1

    # Print results
    print(f"\nConverged: {result.converged}")
    print(f"Evaluations: {result.n_evaluations}")
    print(f"Runtime: {result.runtime_s:.1f}s")

    print_metrics_table(result.best_metrics, "Optimal Design")

    # Save if requested
    if args.output:
        safe_metrics = {
            k: (v if not isinstance(v, float) or v == v else None)
            for k, v in result.best_metrics.items()
        }
        output_data = {
            "objective": args.objective,
            "sense": args.sense,
            "objective_value": result.objective_value,
            "converged": result.converged,
            "n_evaluations": result.n_evaluations,
            "runtime_s": result.runtime_s,
            "metrics": safe_metrics,
        }
        with open(args.output, "w") as f:
            json.dump(output_data, f, indent=2)
        print(f"\nResult saved to: {args.output}")

    return 0


def _cmd_optimize_nsga2(args, design_space, scenario, requirements) -> int:
    """Run the multi-objective NSGA-II path of pasys optimize."""
    try:
        from phased_array_systems.trades.moo import optimize_pareto
    except ImportError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    objectives: list[tuple[str, Literal["minimize", "maximize"]]] = [
        (args.objective, cast(Literal["minimize", "maximize"], args.sense))
    ]
    if args.objective2:
        try:
            metric, sense = args.objective2.rsplit(":", 1)
        except ValueError:
            print("Error: --objective2 must be metric:sense", file=sys.stderr)
            return 1
        if sense not in ("minimize", "maximize"):
            print("Error: --objective2 sense must be minimize or maximize", file=sys.stderr)
            return 1
        objectives.append((metric, cast(Literal["minimize", "maximize"], sense)))

    print(f"Optimizing (NSGA-II): {', '.join(f'{s} {m}' for m, s in objectives)}")
    print(f"Generations: {args.generations}, population: {args.population}, seed: {args.seed}")

    try:
        front = optimize_pareto(
            design_space=design_space,
            scenario=scenario,
            objectives=objectives,
            requirements=requirements,
            n_generations=args.generations,
            pop_size=args.population,
            seed=args.seed,
        )
    except Exception as e:
        print(f"Error during optimization: {e}", file=sys.stderr)
        return 1

    print(f"\nPareto-optimal designs: {len(front)}")
    show_cols = ["case_id", *[m for m, _ in objectives]]
    print(front[[c for c in show_cols if c in front.columns]].to_string(index=False))

    if args.output:
        from phased_array_systems.io.exporters import export_results

        export_results(front, args.output)
        print(f"\nPareto front saved to: {args.output}")

    return 0


def _cmd_sensitivity_sobol(args, config, scenario, requirements) -> int:
    """Run the Sobol path of pasys sensitivity."""
    try:
        from phased_array_systems.trades.sensitivity import sobol_sensitivity
    except ImportError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    from phased_array_systems.trades.design_space import DesignSpace

    doe_config = config.doe
    if doe_config is None or not doe_config.variables:
        print("Error: Config must define a doe section with variables", file=sys.stderr)
        return 1

    design_space = DesignSpace(name=config.name or "Sobol")
    for var in doe_config.variables:
        if var.type == "categorical":
            print(f"Skipping categorical variable for Sobol: {var.name}")
            continue
        design_space.add_variable(var.name, type=var.type, low=var.low, high=var.high)

    if design_space.n_dims == 0:
        print("Error: No numeric variables for Sobol analysis", file=sys.stderr)
        return 1

    # Constant architecture fields come from the config's architecture block
    arch = config.get_architecture()
    base_config = {
        k: v for k, v in arch.model_dump_flat().items() if k not in design_space.variable_names
    }

    metric_keys = [args.metric] if args.metric else ["g_peak_db"]
    print(f"Sobol sensitivity: {design_space.n_dims} variables, n_base={args.samples}")

    try:
        df = sobol_sensitivity(
            design_space,
            scenario,
            metric_keys,
            requirements=requirements,
            base_config=base_config,
            n_base=args.samples,
            seed=42,
        )
    except Exception as e:
        print(f"Error during Sobol analysis: {e}", file=sys.stderr)
        return 1

    print(df.to_string(index=False))

    if args.output:
        from phased_array_systems.io.exporters import export_results

        export_results(df, args.output)
        print(f"\nSaved to: {args.output}")

    return 0


def cmd_sensitivity(args: argparse.Namespace) -> int:
    """Execute OAT sensitivity analysis."""
    from phased_array_systems.io import load_config
    from phased_array_systems.trades.sensitivity import (
        DEFAULT_METRIC_KEYS,
        compute_sensitivity_coefficients,
        oat_sensitivity,
    )

    if not args.config.exists():
        print(f"Error: Config file not found: {args.config}", file=sys.stderr)
        return 1

    try:
        config = load_config(args.config)
    except Exception as e:
        print(f"Error loading config: {e}", file=sys.stderr)
        return 1

    arch = config.get_architecture()
    scenario = config.get_scenario()
    requirements = config.get_requirement_set()

    if scenario is None:
        print("Error: Config must define a scenario", file=sys.stderr)
        return 1

    if getattr(args, "sens_method", "oat") == "sobol":
        return _cmd_sensitivity_sobol(args, config, scenario, requirements)

    # Build param_ranges from DOE config if available
    doe_config = config.doe
    param_ranges: dict[str, list[float]] = {}

    if doe_config is not None and doe_config.variables:
        for var in doe_config.variables:
            if var.type in ("float", "continuous") and var.low is not None and var.high is not None:
                param_ranges[var.name] = [var.low, var.high]
    else:
        print("Warning: No design_space in config; using default parameter ranges")
        param_ranges = {
            "array.nx": [4, 32],
            "array.ny": [4, 32],
            "rf.tx_power_w_per_elem": [0.1, 10.0],
        }

    print(f"Running OAT sensitivity: {len(param_ranges)} parameters, {args.steps} steps each")

    # Track the defaults plus the requested metric. The defaults are comms
    # metrics, so a radar metric such as snr_margin_db would otherwise produce
    # no rows; passing the requested metric alone cut every saved sweep down to
    # one column, because --metric always has a value.
    metric_keys = list(DEFAULT_METRIC_KEYS)
    if args.metric and args.metric not in metric_keys:
        metric_keys.append(args.metric)
    try:
        sweep_df = oat_sensitivity(
            arch,
            scenario,
            param_ranges,
            metric_keys=metric_keys,
            requirements=requirements,
            n_steps=args.steps,
        )
    except (ValueError, AttributeError) as e:
        # ValueError: no valid sweep points, or an unknown field.
        # AttributeError: an unknown path segment such as "arry.nx".
        print(f"Error: {e}", file=sys.stderr)
        return 1
    coeffs = compute_sensitivity_coefficients(sweep_df)
    if coeffs.empty:
        print(
            "Error: no swept parameter kept two or more valid points, so no "
            "sensitivity coefficient can be computed; widen the ranges or add steps",
            file=sys.stderr,
        )
        return 1

    # Display results
    print(f"\nSensitivity Coefficients (metric: {args.metric})")
    print("=" * 60)
    metric_coeffs = coeffs[coeffs["metric"] == args.metric].sort_values(
        "sensitivity", ascending=False
    )
    for _, row in metric_coeffs.iterrows():
        print(
            f"  {row['parameter']:30s}  S={row['sensitivity']:.4f}  "
            f"[{row['metric_min']:.2f} .. {row['metric_max']:.2f}]"
        )

    # Save if requested
    if args.output:
        if str(args.output).endswith(".parquet"):
            sweep_df.to_parquet(args.output, index=False)
        else:
            sweep_df.to_csv(args.output, index=False)
        print(f"\nResults saved to: {args.output}")

    # Plot if requested
    if args.plot:
        import matplotlib

        matplotlib.use("Agg")

        from phased_array_systems.viz.plots import tornado_plot

        fig = tornado_plot(coeffs, args.metric)
        plot_path = Path("sensitivity_tornado.png")
        fig.savefig(plot_path, dpi=150, bbox_inches="tight")
        print(f"Tornado plot saved to: {plot_path}")

    return 0


def main() -> int:
    """Main entry point."""
    parser = create_parser()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        return 0

    commands = {
        "run": cmd_run,
        "doe": cmd_doe,
        "optimize": cmd_optimize,
        "report": cmd_report,
        "pareto": cmd_pareto,
        "sensitivity": cmd_sensitivity,
    }

    return commands[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
