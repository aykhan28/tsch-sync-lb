# analysis/

Analytical A1–A4 scripts, Cooja log parsers and plotting scripts. Results are reported as mean ± std over at least 3 random seeds.

`make_report_figures.py` redraws the ten report figures at print size (6.7 in wide, 300 DPI, 9–11 pt text) from the stored `docs/*_results.json` files only; it runs no simulation and reads no logs. Run it after the parsers, then rebuild the PDF with `report/build_report.py`.
