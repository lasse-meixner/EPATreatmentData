"""Command-line interface for sdwis-treatment-pivot."""

import click
import pandas as pd

from sdwis_treatment_pivot import build_instance_panel


@click.command()
@click.argument("input_path", type=click.Path(exists=True))
@click.argument("output_path", type=click.Path())
@click.option(
    "-q", "--quiet",
    is_flag=True,
    default=False,
    help="Suppress progress messages.",
)
def main(input_path: str, output_path: str, quiet: bool) -> None:
    """Build a quarterly instance-level panel from SDWIS treatment data.

    INPUT_PATH is a Parquet file with raw SDWIS treatment records.
    OUTPUT_PATH is where the resulting panel Parquet will be written.
    """
    click.echo(f"Loading {input_path} ...")
    df = pd.read_parquet(input_path)

    panel = build_instance_panel(df, verbose=not quiet)

    panel.to_parquet(output_path, index=False)
    click.echo(f"Saved panel ({len(panel):,} rows) to {output_path}")


if __name__ == "__main__":
    main()
