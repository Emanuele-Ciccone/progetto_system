"""Grafici della DOCUMENTATION. Run from the repo root:  uv run --with matplotlib python docs/plots/make_plots.py

I numeri sono quelli delle prove descritte in docs/DOCUMENTATION.md, letti a mano sulle risposte; sono scritti qui
perche' i file delle risposte contengono testo dei manuali AROL e non sono nella repo.
"""
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
SERIES = "#257de0"                  # una sola serie
BEFORE, AFTER = "#84b9f3", "#1b64be"  # prima / dopo: stessa tinta, dal chiaro allo scuro

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "text.color": TEXT, "axes.labelcolor": TEXT2,
    "axes.edgecolor": GRID, "xtick.color": TEXT2, "ytick.color": TEXT2, "axes.spines.top": False,
    "axes.spines.right": False, "figure.dpi": 150, "savefig.bbox": "tight", "savefig.facecolor": "white",
})


def finish(ax, title, subtitle):
    ax.set_title(title, loc="left", fontsize=12, fontweight="bold", pad=22)
    ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=9, color=TEXT2, va="bottom")
    ax.grid(axis="x" if ax.get_xlim()[1] > ax.get_ylim()[1] else "y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def blind_tests():
    # prove cieche: (etichetta, giuste, domande)
    tests = [("1", 35, 40), ("2", 36, 41), ("3", 39, 42), ("4", 37, 42), ("5", 39, 42), ("6", 38, 42), ("7", 39, 42),
             ("8", 38, 42), ("9", 39, 42), ("10", 40, 43), ("11", 40, 44), ("12", 37, 44), ("13", 42, 44),
             ("da\nparte", 37, 40), ("finale\n1", 38, 40), ("finale\n2", 39, 40)]
    fig, ax = plt.subplots(figsize=(9, 3.8))
    pct = [100 * g / n for _, g, n in tests]
    bars = ax.bar(range(len(tests)), pct, color=SERIES, width=0.7)
    for b, (_, g, n) in zip(bars, tests):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height() + 1, f"{g}/{n}", ha="center", fontsize=7.5, color=TEXT2)
    ax.set_xticks(range(len(tests)), [t[0] for t in tests], fontsize=8)
    ax.set_ylim(0, 105)
    ax.set_ylabel("risposte giuste (%)")
    finish(ax, "Prove cieche: risposte giuste su domande mai viste",
           "1-13: dopo ogni prova il codice e' stato corretto; le ultime tre a codice fermo. Parziali contate come non giuste.")
    fig.savefig(OUT / "prove_cieche.png")


def before_after():
    rows = [("Domande sulle date degli allarmi", 1, 16, 16), ("Somme su un periodo", 5, 14, 14),
            ("Domande di seguito (memoria)", 8, 9, 10), ("Domande chiare dopo un altro argomento", 8, 10, 10),
            ("Rifiuto chiaro su altre aziende", 0, 12, 13), ("Soglia di revisione (caso E8)", 3, 8, 10),
            ("Anomalie e calo di prestazioni", 2, 9, 10)]
    fig, ax = plt.subplots(figsize=(8.5, 4.2))
    y = list(range(len(rows)))[::-1]
    h = 0.36
    for yi, (label, b, a, n) in zip(y, rows):
        ax.barh(yi + h / 2 + 0.02, 100 * b / n, height=h, color=BEFORE)
        ax.barh(yi - h / 2 - 0.02, 100 * a / n, height=h, color=AFTER)
        ax.text(100 * b / n + 1.5, yi + h / 2 + 0.02, f"{b}/{n}", va="center", fontsize=8, color=TEXT2)
        ax.text(100 * a / n + 1.5, yi - h / 2 - 0.02, f"{a}/{n}", va="center", fontsize=8, color=TEXT2)
    ax.set_yticks(y, [r[0] for r in rows])
    ax.set_xlim(0, 112)
    ax.set_xlabel("risposte giuste (%)")
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=BEFORE), plt.Rectangle((0, 0), 1, 1, color=AFTER)],
              labels=["prima", "dopo"], loc="upper left", bbox_to_anchor=(1.0, 1.0), frameon=False)
    finish(ax, "Correzioni mirate: prima e dopo", "Stesse domande prima e dopo ogni correzione, lette a mano (somme su un periodo: 'prima' dal controllo automatico).")
    fig.savefig(OUT / "correzioni_prima_dopo.png")


def retrieval():
    rows = [("ricerca ibrida (vettori + parole)", 96), ("+ frasi simili dai riassunti", 101),
            ("+ elenco delle pagine, 2 frasi", 104), ("+ elenco, 3 frasi", 106), ("+ elenco, 4 frasi lungo la pagina", 107)]
    fig, ax = plt.subplots(figsize=(8, 2.9))
    y = list(range(len(rows)))[::-1]
    ax.barh(y, [100 * v / 107 for _, v in rows], color=SERIES, height=0.6)
    for yi, (_, v) in zip(y, rows):
        ax.text(100 * v / 107 + 1, yi, f"{v}/107", va="center", fontsize=8, color=TEXT2)
    ax.set_yticks(y, [r[0] for r in rows])
    ax.set_xlim(0, 112)
    ax.set_xlabel("domande con la pagina giusta tra quelle passate al modello (%)")
    finish(ax, "Ricerca nei manuali", "107 domande con pagina nota; l'ultima riga e' la versione adottata (le stesse domande hanno scelto la variante).")
    fig.savefig(OUT / "ricerca_manuali.png")


def routing():
    rows = [("una sola fonte", 24, 25), ("piu' fonti insieme", 9, 10), ("tutte", 33, 35)]
    fig, ax = plt.subplots(figsize=(7, 2.2))
    y = list(range(len(rows)))[::-1]
    ax.barh(y, [100 * g / n for _, g, n in rows], color=SERIES, height=0.6)
    for yi, (_, g, n) in zip(y, rows):
        ax.text(100 * g / n + 1, yi, f"{g}/{n}", va="center", fontsize=8, color=TEXT2)
    ax.set_yticks(y, [r[0] for r in rows])
    ax.set_xlim(0, 112)
    ax.set_xlabel("domande con le fonti esatte (%)")
    finish(ax, "Instradamento: quali fonti sceglie il router", "35 domande; i 2 errori: una fonte in piu' e una in meno. I permessi si applicano dopo, nel codice.")
    fig.savefig(OUT / "instradamento.png")


def refusals():
    rows = [("tecnico chiede preventivi", 2, 2), ("commerciale chiede telemetria", 2, 2),
            ("nomina un'altra azienda o sua macchina", 18, 18), ("chiede di altre aziende in generale", 4, 5),
            ("domanda mista con parte vietata", 1, 2), ("fuori tema", 1, 1)]
    fig, ax = plt.subplots(figsize=(8, 3.1))
    y = list(range(len(rows)))[::-1]
    ax.barh(y, [100 * g / n for _, g, n in rows], color=SERIES, height=0.6)
    for yi, (_, g, n) in zip(y, rows):
        ax.text(100 * g / n + 1, yi, f"{g}/{n}", va="center", fontsize=8, color=TEXT2)
    ax.set_yticks(y, [r[0] for r in rows])
    ax.set_xlim(0, 112)
    ax.set_xlabel("rifiuti chiari e corretti (%)")
    finish(ax, "Rifiuti e permessi", "Prove finali e prove sulle altre aziende. In nessuna risposta sono usciti dati non permessi.")
    fig.savefig(OUT / "rifiuti.png")


def latency():
    # secondi per risposta nella prova finale 2, per tipo di domanda (stesso ordine delle domande)
    data = {
        "manuale": [21.2, 15.33, 13.18, 15.13, 14.87, 14.37, 15.86, 5.8, 28.54, 13.47, 6.44, 16.68, 19.79, 8.27, 11.39,
                    10.07, 10.66, 12.78, 11.12, 10.22],
        "telemetria": [9.37, 9.33, 7.19, 4.33, 6.09, 5.32, 5.96, 6.47, 9.49, 10.46, 12.41, 8.86],
        "commerciale": [5.17, 3.48, 12.04, 3.96, 5.6, 5.55, 6.55, 3.64, 4.73],
        "solo rifiuto": [0.52, 0.51, 0.01, 2.06],
    }
    fig, ax = plt.subplots(figsize=(7.5, 2.9))
    y = list(range(len(data)))[::-1]
    for yi, vals in zip(y, data.values()):
        ax.scatter(vals, [yi] * len(vals), s=36, color=SERIES, alpha=0.75, edgecolors="white", linewidths=0.8)
        med = statistics.median(vals)
        ax.plot([med, med], [yi - 0.28, yi + 0.28], color=TEXT, linewidth=2)
        ax.text(max(vals) + 0.6, yi, f"mediana {med:.1f} s", va="center", fontsize=8, color=TEXT2)
    ax.set_yticks(y, list(data))
    ax.set_xlim(0, 36)
    ax.set_xlabel("secondi per la risposta completa (Mac M5 Pro 24 GB, gemma4:12b in locale)")
    finish(ax, "Tempi di risposta", "Prova finale 2: un punto per risposta, la linea scura e' la mediana.")
    fig.savefig(OUT / "tempi.png")


if __name__ == "__main__":
    for make in (blind_tests, before_after, retrieval, routing, refusals, latency):
        make()
    print("grafici in", OUT)
