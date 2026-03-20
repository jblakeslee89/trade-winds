const fs = require("fs");
const {
  Document, Packer, Paragraph, TextRun, Table, TableRow, TableCell,
  Header, Footer, AlignmentType, HeadingLevel, BorderStyle, WidthType,
  ShadingType, PageNumber, PageBreak, LevelFormat,
} = require("docx");

// ── Color palette ──────────────────────────────────────────────────
const NAVY    = "1B2A4A";
const BLUE    = "2E75B6";
const LTBLUE  = "D5E8F0";
const GOLD    = "D4A843";
const GRAY    = "5A5A5A";
const LTGRAY  = "F2F2F2";
const WHITE   = "FFFFFF";
const GREEN_BG = "E8F5E9";
const AMBER_BG = "FFF8E1";
const RED_BG   = "FFEBEE";
const BLUE_BG  = "E3F2FD";

// ── Helper: styled table ───────────────────────────────────────────
const thinBorder = { style: BorderStyle.SINGLE, size: 1, color: "CCCCCC" };
const borders = { top: thinBorder, bottom: thinBorder, left: thinBorder, right: thinBorder };
const cellMargins = { top: 60, bottom: 60, left: 100, right: 100 };

function headerCell(text, width) {
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    borders,
    shading: { fill: NAVY, type: ShadingType.CLEAR },
    margins: cellMargins,
    verticalAlign: "center",
    children: [new Paragraph({
      alignment: AlignmentType.CENTER,
      children: [new TextRun({ text, bold: true, color: WHITE, font: "Arial", size: 20 })],
    })],
  });
}

function bodyCell(text, width, opts = {}) {
  const { bold, color, fill, align } = opts;
  return new TableCell({
    width: { size: width, type: WidthType.DXA },
    borders,
    shading: fill ? { fill, type: ShadingType.CLEAR } : undefined,
    margins: cellMargins,
    verticalAlign: "center",
    children: [new Paragraph({
      alignment: align || AlignmentType.LEFT,
      children: [new TextRun({
        text,
        bold: bold || false,
        color: color || GRAY,
        font: "Arial",
        size: 20,
      })],
    })],
  });
}

// ── Helper: callout box ────────────────────────────────────────────
function calloutBox(text, fillColor) {
  const noBorder = { style: BorderStyle.NONE, size: 0, color: WHITE };
  return new Table({
    width: { size: 9360, type: WidthType.DXA },
    columnWidths: [9360],
    rows: [new TableRow({
      children: [new TableCell({
        width: { size: 9360, type: WidthType.DXA },
        borders: {
          top: noBorder, bottom: noBorder, right: noBorder,
          left: { style: BorderStyle.SINGLE, size: 12, color: BLUE },
        },
        shading: { fill: fillColor, type: ShadingType.CLEAR },
        margins: { top: 100, bottom: 100, left: 200, right: 200 },
        children: [new Paragraph({
          spacing: { line: 300 },
          children: [new TextRun({ text, font: "Arial", size: 21, italics: true, color: NAVY })],
        })],
      })],
    })],
  });
}

// ── Helper: grade row ──────────────────────────────────────────────
function gradeRow(grade, meaning, fillColor) {
  return new TableRow({
    children: [
      new TableCell({
        width: { size: 1200, type: WidthType.DXA },
        borders,
        shading: { fill: fillColor, type: ShadingType.CLEAR },
        margins: cellMargins,
        verticalAlign: "center",
        children: [new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ text: grade, bold: true, font: "Arial", size: 28, color: NAVY })],
        })],
      }),
      new TableCell({
        width: { size: 8160, type: WidthType.DXA },
        borders,
        shading: { fill: fillColor, type: ShadingType.CLEAR },
        margins: { top: 80, bottom: 80, left: 160, right: 160 },
        verticalAlign: "center",
        children: [new Paragraph({
          spacing: { line: 280 },
          children: [new TextRun({ text: meaning, font: "Arial", size: 21, color: GRAY })],
        })],
      }),
    ],
  });
}

// ── Helpers: text shortcuts ────────────────────────────────────────
function bodyText(text, opts = {}) {
  return new Paragraph({
    spacing: { after: 200, line: 300 },
    children: [new TextRun({ text, font: "Arial", size: 22, color: GRAY, ...opts })],
  });
}

function richPara(runs) {
  return new Paragraph({
    spacing: { after: 200, line: 300 },
    children: runs.map(r => {
      if (typeof r === "string") return new TextRun({ text: r, font: "Arial", size: 22, color: GRAY });
      return new TextRun({ font: "Arial", size: 22, color: GRAY, ...r });
    }),
  });
}

function sectionHeading(num, title) {
  return new Paragraph({
    spacing: { before: 480, after: 200 },
    border: { bottom: { style: BorderStyle.SINGLE, size: 2, color: BLUE, space: 6 } },
    children: [
      new TextRun({ text: `${num}. `, font: "Arial", size: 28, color: BLUE, bold: true }),
      new TextRun({ text: title, font: "Arial", size: 28, color: NAVY, bold: true }),
    ],
  });
}

function subHeading(text) {
  return new Paragraph({
    spacing: { before: 300, after: 120 },
    children: [new TextRun({ text, font: "Arial", size: 24, color: NAVY, bold: true })],
  });
}

function partHeading(text) {
  return new Paragraph({
    spacing: { before: 200, after: 300 },
    alignment: AlignmentType.CENTER,
    border: {
      top: { style: BorderStyle.SINGLE, size: 3, color: GOLD, space: 8 },
      bottom: { style: BorderStyle.SINGLE, size: 3, color: GOLD, space: 8 },
    },
    children: [new TextRun({ text, font: "Arial", size: 36, color: NAVY, bold: true })],
  });
}

function bullet(label, desc) {
  return new Paragraph({
    numbering: { reference: "bullets", level: 0 },
    spacing: { after: 120, line: 300 },
    children: [
      new TextRun({ text: label + " ", font: "Arial", size: 22, bold: true, color: NAVY }),
      new TextRun({ text: desc, font: "Arial", size: 22, color: GRAY }),
    ],
  });
}

function emptyLine() {
  return new Paragraph({ spacing: { after: 80 }, children: [] });
}

// ════════════════════════════════════════════════════════════════════
// BUILD DOCUMENT
// ════════════════════════════════════════════════════════════════════

const doc = new Document({
  styles: {
    default: {
      document: {
        run: { font: "Arial", size: 22, color: GRAY },
      },
    },
    paragraphStyles: [
      {
        id: "Heading1", name: "Heading 1", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 36, bold: true, font: "Arial", color: NAVY },
        paragraph: { spacing: { before: 360, after: 240 }, outlineLevel: 0 },
      },
      {
        id: "Heading2", name: "Heading 2", basedOn: "Normal", next: "Normal", quickFormat: true,
        run: { size: 28, bold: true, font: "Arial", color: BLUE },
        paragraph: { spacing: { before: 240, after: 180 }, outlineLevel: 1 },
      },
    ],
  },
  numbering: {
    config: [
      {
        reference: "bullets",
        levels: [{
          level: 0, format: LevelFormat.BULLET, text: "\u2022", alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: 720, hanging: 360 } } },
        }],
      },
      {
        reference: "numbers",
        levels: [{
          level: 0, format: LevelFormat.DECIMAL, text: "%1.", alignment: AlignmentType.LEFT,
          style: { paragraph: { indent: { left: 720, hanging: 360 } } },
        }],
      },
    ],
  },
  sections: [
    // ── COVER PAGE ─────────────────────────────────────────────────
    {
      properties: {
        page: {
          size: { width: 12240, height: 15840 },
          margin: { top: 1440, right: 1440, bottom: 1440, left: 1440 },
        },
      },
      children: [
        emptyLine(), emptyLine(), emptyLine(), emptyLine(), emptyLine(),
        emptyLine(), emptyLine(), emptyLine(),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ text: "TRADE WINDS", font: "Arial", size: 56, bold: true, color: NAVY })],
        }),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          spacing: { after: 100 },
          children: [new TextRun({ text: "EDGE", font: "Arial", size: 56, bold: true, color: BLUE })],
        }),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          spacing: { after: 40 },
          border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: GOLD, space: 1 } },
          children: [],
        }),
        emptyLine(),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          spacing: { after: 100 },
          children: [new TextRun({ text: "How It Works", font: "Arial", size: 36, color: GOLD, italics: true })],
        }),
        emptyLine(), emptyLine(),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ text: "A plain-language guide to the valuation systems behind", font: "Arial", size: 24, color: GRAY })],
        }),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ text: "the AYRL Draft Tracker and In-Season Move Evaluator", font: "Arial", size: 24, color: GRAY })],
        }),
        emptyLine(), emptyLine(), emptyLine(), emptyLine(),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          children: [new TextRun({ text: "AYRL 2026 Draft  |  March 28, 2026", font: "Arial", size: 22, color: BLUE, bold: true })],
        }),
        new Paragraph({
          alignment: AlignmentType.CENTER,
          spacing: { after: 80 },
          children: [new TextRun({ text: "1221 Sixth Avenue, New York", font: "Arial", size: 20, color: GRAY })],
        }),
      ],
    },
    // ── PART I: DRAFT TOOL ──────────────────────────────────────────
    {
      properties: {
        page: {
          size: { width: 12240, height: 15840 },
          margin: { top: 1440, right: 1440, bottom: 1200, left: 1440 },
        },
      },
      headers: {
        default: new Header({
          children: [new Paragraph({
            border: { bottom: { style: BorderStyle.SINGLE, size: 2, color: BLUE, space: 4 } },
            children: [
              new TextRun({ text: "Trade Winds Edge", font: "Arial", size: 18, color: BLUE, italics: true }),
              new TextRun({ text: "\t\t", font: "Arial", size: 18 }),
              new TextRun({ text: "AYRL 2026", font: "Arial", size: 18, color: GRAY }),
            ],
          })],
        }),
      },
      footers: {
        default: new Footer({
          children: [new Paragraph({
            alignment: AlignmentType.CENTER,
            children: [
              new TextRun({ text: "Page ", font: "Arial", size: 18, color: GRAY }),
              new TextRun({ children: [PageNumber.CURRENT], font: "Arial", size: 18, color: GRAY }),
            ],
          })],
        }),
      },
      children: [
        partHeading("Part I: The Draft Tool"),
        emptyLine(),

        // ── Section 1 ──────────────────────────────────────────
        sectionHeading("1", "What This Tool Does"),
        richPara([
          "The draft tool takes three independent expert forecasting systems, blends them into a single projection for every eligible player, and converts those projections into a ",
          { text: "dollar value", bold: true },
          " calibrated to the AYRL auction format ($260 per team, 12 teams, 23-man rosters). The dollar value reflects how much each player is ",
          { text: "\"worth\"", italics: true },
          " relative to every other draftable player, adjusted for positional scarcity and how much the forecasting systems agree with each other.",
        ]),

        // ── Section 2 ──────────────────────────────────────────
        sectionHeading("2", "The Three Forecasting Systems"),
        bodyText("We blend three projection systems, each with a different methodology:"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [2200, 1100, 6060],
          rows: [
            new TableRow({ children: [headerCell("System", 2200), headerCell("Weight", 1100), headerCell("What It Does", 6060)] }),
            new TableRow({ children: [
              bodyCell("ATC", 2200, { bold: true, color: NAVY }),
              bodyCell("45%", 1100, { bold: true, align: AlignmentType.CENTER, color: BLUE }),
              bodyCell("Averages dozens of expert forecasts. \"The wisdom of the crowd.\" Most stable and consensus-driven.", 6060),
            ]}),
            new TableRow({ children: [
              bodyCell("Steamer", 2200, { bold: true, color: NAVY }),
              bodyCell("35%", 1100, { bold: true, align: AlignmentType.CENTER, color: BLUE }),
              bodyCell("Pure statistical model using historical data and aging curves. Most rigorous single system. Includes built-in uncertainty estimates.", 6060),
            ]}),
            new TableRow({ children: [
              bodyCell("ZiPS", 2200, { bold: true, color: NAVY }),
              bodyCell("20%", 1100, { bold: true, align: AlignmentType.CENTER, color: BLUE }),
              bodyCell("Independent statistical model with its own aging curves. Often catches breakout candidates and aging declines the others miss.", 6060),
            ]}),
          ],
        }),
        emptyLine(),
        calloutBox("Why three? Blends consistently outperform any individual system. If Steamer is too bullish on power and ZiPS is too bearish, the blend lands closer to reality than either one alone.", LTBLUE),
        emptyLine(),
        richPara([
          { text: "Playing time comes from Depth Charts.", bold: true },
          " Each system projects talent (how good a player is per plate appearance), but playing time (how many plate appearances they will get) comes from Fangraphs' Depth Charts system, which tracks real lineup decisions, injuries, and roster construction.",
        ]),

        // ── Section 3 ──────────────────────────────────────────
        sectionHeading("3", "From Stats to Standings Gain Points (SGP)"),
        richPara([
          "Raw stats (45 HR, 110 RBI) don't directly tell you how valuable a player is. A home run and a stolen base aren't worth the same thing; it depends on how tightly packed the AYRL standings are in each category. ",
          { text: "Standings Gain Points (SGP)", bold: true },
          " answer the question: ",
          { text: "\"How many places in the standings does this player move your team in each category?\"", italics: true },
        ]),
        bodyText("The tool calculates SGP from AYRL's actual standings over the past five seasons (2021-2025):"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [1400, 2200, 5760],
          rows: [
            new TableRow({ children: [headerCell("Category", 1400), headerCell("1 SGP =", 2200), headerCell("What That Means", 5760)] }),
            new TableRow({ children: [bodyCell("HR", 1400, {bold:true,color:NAVY}), bodyCell("~10 home runs", 2200, {align:AlignmentType.CENTER}), bodyCell("Moving from 200 to 210 team HR gains one standings spot", 5760)] }),
            new TableRow({ children: [bodyCell("R", 1400, {bold:true,color:NAVY}), bodyCell("~20 runs", 2200, {align:AlignmentType.CENTER}), bodyCell("Runs are abundant, so each one matters less", 5760)] }),
            new TableRow({ children: [bodyCell("RBI", 1400, {bold:true,color:NAVY}), bodyCell("~19 RBI", 2200, {align:AlignmentType.CENTER}), bodyCell("Similar to runs", 5760)] }),
            new TableRow({ children: [bodyCell("SB", 1400, {bold:true,color:NAVY}), bodyCell("~9 steals", 2200, {align:AlignmentType.CENTER}), bodyCell("Steals are scarcer, so each one is more impactful", 5760)] }),
            new TableRow({ children: [bodyCell("AVG", 1400, {bold:true,color:NAVY}), bodyCell("Very small", 2200, {align:AlignmentType.CENTER}), bodyCell("Even a few points of batting average can shift standings", 5760)] }),
            new TableRow({ children: [bodyCell("W", 1400, {bold:true,color:NAVY}), bodyCell("~3.5 wins", 2200, {align:AlignmentType.CENTER}), bodyCell("Pitcher wins are rare and lumpy", 5760)] }),
            new TableRow({ children: [bodyCell("K", 1400, {bold:true,color:NAVY}), bodyCell("~42 strikeouts", 2200, {align:AlignmentType.CENTER}), bodyCell("Strikeouts are plentiful, so each one matters less", 5760)] }),
            new TableRow({ children: [bodyCell("SV", 1400, {bold:true,color:NAVY}), bodyCell("~6 saves", 2200, {align:AlignmentType.CENTER}), bodyCell("Closer-dependent; volatile from year to year", 5760)] }),
            new TableRow({ children: [bodyCell("ERA", 1400, {bold:true,color:NAVY}), bodyCell("~0.08", 2200, {align:AlignmentType.CENTER}), bodyCell("Tiny fractions of ERA separate standings spots", 5760)] }),
            new TableRow({ children: [bodyCell("WHIP", 1400, {bold:true,color:NAVY}), bodyCell("~0.02", 2200, {align:AlignmentType.CENTER}), bodyCell("Tight packing means small WHIP changes matter a lot", 5760)] }),
          ],
        }),
        emptyLine(),
        richPara([
          { text: "Rate stats (AVG, ERA, WHIP) work differently.", bold: true },
          " For counting stats like HR, more is always better. Rate stats are trickier: a player's batting average affects the team average only in proportion to how many plate appearances they get. A .300 hitter with 600 PA improves your team average more than a .300 hitter with 200 PA.",
        ]),

        // ── Section 4 ──────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("4", "From SGP to Dollar Values"),
        bodyText("Once every player has a total SGP (the sum across all 10 categories), the tool converts SGP into dollars through three steps:"),
        richPara([
          { text: "Step 1: Determine replacement level.", bold: true, color: NAVY },
          " In a 12-team league drafting 23-man rosters, 276 players will be drafted. Roughly 168 slots go to hitters and 108 to pitchers. The player ranked 168th among hitters is the \"replacement level\" hitter. Replacement level represents the best player you could get for $1 at the end of the draft.",
        ]),
        richPara([
          { text: "Step 2: Compute above-replacement SGP.", bold: true, color: NAVY },
          " Each player's value is measured as the gap between their SGP and replacement level. A player with 15 total SGP where replacement level is 2 SGP has 13 above-replacement SGP. Players below replacement level are worth $0.",
        ]),
        richPara([
          { text: "Step 3: Allocate dollars proportionally.", bold: true, color: NAVY },
          " The total auction pool is $3,120 (12 teams x $260). This money is split roughly 67% to hitters ($2,091) and 33% to pitchers ($1,014). Each player's share is proportional to their share of above-replacement SGP.",
        ]),
        calloutBox("A $33 player is not \"worth $33\" the way a stock is worth its price. The dollar value is relative: given the other 275 players being drafted and the total money in the room, this player should cost $33 if everyone bids rationally.", AMBER_BG),

        // ── Section 5 ──────────────────────────────────────────
        emptyLine(),
        sectionHeading("5", "Positional Scarcity"),
        bodyText("Not all positions are equally deep. A catcher who hits .260 with 20 HR is far rarer than an outfielder with the same stats. The tool applies small multipliers:"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [2000, 1400, 5960],
          rows: [
            new TableRow({ children: [headerCell("Position", 2000), headerCell("Multiplier", 1400), headerCell("Why", 5960)] }),
            new TableRow({ children: [bodyCell("C (Catcher)", 2000, {bold:true,color:NAVY}), bodyCell("1.15x", 1400, {bold:true,align:AlignmentType.CENTER,color:BLUE}), bodyCell("Catchers are scarce and bad. A decent-hitting catcher is worth more because alternatives are so much worse.", 5960)] }),
            new TableRow({ children: [bodyCell("SS (Shortstop)", 2000, {bold:true,color:NAVY}), bodyCell("1.05x", 1400, {align:AlignmentType.CENTER}), bodyCell("Slightly thin; good shortstops command a small premium.", 5960)] }),
            new TableRow({ children: [bodyCell("2B (Second Base)", 2000, {bold:true,color:NAVY}), bodyCell("1.02x", 1400, {align:AlignmentType.CENTER}), bodyCell("Very slight premium.", 5960)] }),
            new TableRow({ children: [bodyCell("3B, OF", 2000, {bold:true,color:NAVY}), bodyCell("1.00x", 1400, {align:AlignmentType.CENTER}), bodyCell("Average depth. No adjustment.", 5960)] }),
            new TableRow({ children: [bodyCell("1B (First Base)", 2000, {bold:true,color:NAVY}), bodyCell("0.98x", 1400, {align:AlignmentType.CENTER}), bodyCell("Deep position; many capable hitters available.", 5960)] }),
            new TableRow({ children: [bodyCell("DH", 2000, {bold:true,color:NAVY}), bodyCell("0.95x", 1400, {align:AlignmentType.CENTER,color:"B71C1C"}), bodyCell("DH-only hitters offer no positional flexibility.", 5960)] }),
          ],
        }),

        // ── Section 6 ──────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("6", "Consensus Grades"),
        richPara([
          "This is where the tool goes beyond standard auction valuation. ",
          { text: "The core insight:", bold: true },
          " when the three projection systems disagree significantly about an expensive player, that player tends to underperform his projected dollar value. This is backed by backtesting of ATC's data from 2019-2024 across over a thousand hitter-seasons.",
        ]),
        bodyText("The reason is asymmetric risk. A $33 player is already projected near his ceiling. If Steamer says 40 HR and ZiPS says 50 HR, the blend says 45. But the scenarios where Steamer is right (player worth $28) outnumber the scenarios where ZiPS is right (worth $38). For expensive players, disagreement mostly creates downside."),
        bodyText("For cheap players ($0-5), this logic reverses. A $2 player can't fall below $0 (replacement level), but upside from disagreement is real. So the tool only discounts expensive players where the experts disagree."),
        subHeading("The Grades"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [1200, 8160],
          rows: [
            gradeRow("A", "Systems agree on this player. You're getting what you pay for.", GREEN_BG),
            gradeRow("B", "Modest disagreement. Fair price, normal risk.", LTBLUE),
            gradeRow("C", "Notable disagreement. Price may be slightly generous.", AMBER_BG),
            gradeRow("D", "Systems meaningfully disagree. Price carries real downside risk.", RED_BG),
          ],
        }),
        emptyLine(),
        subHeading("The + Suffix"),
        calloutBox("The letter is how much you should trust the dollar amount. The + tells you which direction the doubt leans.", BLUE_BG),
        emptyLine(),
        richPara([
          "When one projection system is notably more optimistic than the others (pulling the blended average upward), the player gets a ",
          { text: "+", bold: true, color: GOLD },
          ". This means the dollar value already includes some optimism that the other systems don't fully share.",
        ]),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [1200, 8160],
          rows: [
            gradeRow("A+", "Systems agree, and the outlier system sees more upside.", GREEN_BG),
            gradeRow("B+", "Modest disagreement, but the optimistic case is plausible.", LTBLUE),
            gradeRow("C+", "Notable disagreement, but one system sees a breakout.", AMBER_BG),
            gradeRow("D+", "Wide disagreement, but someone sees something the others don't.", RED_BG),
          ],
        }),

        // ── Section 7 ──────────────────────────────────────────
        emptyLine(),
        sectionHeading("7", "What We Left Out of the Dollar Value"),
        richPara([
          { text: "Injury risk", bold: true },
          " is displayed but not baked into the dollar value. The projection systems already account for injury history when they project a player's stats. A player with a history of IL stints already has a lower PA projection, lower counting stats, and a lower dollar value. Applying our own discount on top of that would penalize the same risk twice.",
        ]),
        richPara([
          { text: "PA confidence", bold: true },
          " (how sure we are about projected playing time) is also displayed but not factored in, for the same reason.",
        ]),
        richPara([
          { text: "Why volatility IS included:", bold: true, color: NAVY },
          " Cross-system disagreement is genuinely new information. The individual projection systems don't know what the other systems think. By measuring the disagreement and applying a modest discount for expensive uncertain players, we add a signal the projections themselves cannot capture.",
        ]),

        // ── Section 8 ──────────────────────────────────────────
        sectionHeading("8", "Market Value and Inflation"),
        bodyText("The tool shows three dollar columns:"),
        richPara([
          { text: "$Val (Dollar Value): ", bold: true, color: NAVY },
          "Your pre-draft valuation. This is what the player is \"worth\" before the auction starts, incorporating SGP, scarcity, and the volatility adjustment. ",
          { text: "This is your target bid.", bold: true },
        ]),
        richPara([
          { text: "Mkt $ (Market Value): ", bold: true, color: NAVY },
          "What the player would cost if every dollar were allocated purely by SGP with no scarcity or volatility adjustment. Useful for comparison.",
        ]),
        richPara([
          { text: "Adj $ (Adjusted Dollar): ", bold: true, color: NAVY },
          "Your dollar value, corrected for what is actually happening in the room. As the draft progresses, the tool tracks whether the room is overpaying or underpaying. ",
          { text: "This becomes your best guide once the draft is underway.", bold: true },
        ]),

        // ── Section 9 ──────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("9", "How to Use This on Draft Day"),
        subHeading("Before the Draft"),
        bodyText("Sort by $Val. The list is your ranking of every draftable player, most valuable at the top. Study the grade column. Notice which targets are A-grade (safe bets) versus C or D (risky at their projected price)."),
        subHeading("During the Draft"),
        bullet("Look at Adj $.", "As picks happen, Adj $ updates in real time. This is a better guide than $Val once the draft is underway."),
        bullet("A-grade players:", "Bid confidently up to Adj $. The systems agree, so the price is well-grounded."),
        bullet("B-grade players:", "Normal risk. Bid up to Adj $ but don't stretch much beyond."),
        bullet("C-grade players:", "The price might be slightly generous. If someone else wants to push past Adj $, let them."),
        bullet("D-grade players:", "Real downside risk. Consider letting someone else overpay. If you can get them below Adj $, the discount may justify the uncertainty."),
        new Paragraph({
          numbering: { reference: "bullets", level: 0 },
          spacing: { after: 120, line: 300 },
          children: [
            new TextRun({ text: "The + suffix: ", font: "Arial", size: 22, bold: true, color: GOLD }),
            new TextRun({ text: "One system sees more upside. For A+ or B+, mildly encouraging. For C+ or D+, be cautious: the dollar value is partly built on one system's optimistic outlier.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        subHeading("Late in the Draft"),
        bodyText("Inflation matters most at the end. If the room has been overpaying all day, $1-5 players in the final rounds become real bargains. Watch the inflation percentage in the top bar."),

        // ── Draft Technical Notes ────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        new Paragraph({
          spacing: { before: 200, after: 200 },
          border: { bottom: { style: BorderStyle.SINGLE, size: 2, color: GRAY, space: 6 } },
          children: [new TextRun({ text: "Technical Notes (Draft Tool)", font: "Arial", size: 28, color: GRAY, bold: true, italics: true })],
        }),
        new Paragraph({
          spacing: { after: 160 },
          children: [new TextRun({ text: "For the stats-literate reader who wants the specifics.", font: "Arial", size: 20, color: GRAY, italics: true })],
        }),
        richPara([
          { text: "Blending mechanics: ", bold: true, size: 20, color: NAVY },
          { text: "Each system is merged onto a common player universe (union of all player IDs). Weighted averages use the specified weights (ATC 45%, Steamer 35%, ZiPS 20%), renormalized per player based on coverage. A player in only Steamer and ZiPS gets 35/55 and 20/55.", size: 20 },
        ]),
        richPara([
          { text: "SGP calibration: ", bold: true, size: 20, color: NAVY },
          { text: "Denominators derived from pairwise differences between adjacent final standings positions across all 10 categories, AYRL 2021-2025. Rate baselines (league-average AVG, ERA, WHIP) computed from top-N projected players by PA/IP.", size: 20 },
        ]),
        richPara([
          { text: "Replacement level: ", bold: true, size: 20, color: NAVY },
          { text: "Nth-ranked player in each pool, where N = roster spots allocated. Currently 168 hitter slots (12 x 14) and 108 pitcher slots (12 x 9).", size: 20 },
        ]),
        richPara([
          { text: "Volatility composite: ", bold: true, size: 20, color: NAVY },
          { text: "Signal 1 (60%): cross-system SD per roto category / SGP denominator, averaged, percentile-ranked. Signal 2 (40%): Steamer q90-q10 spread, percentile-ranked. Coverage penalty: +0.15 for 1-system, +0.05 for 2-system players.", size: 20 },
        ]),
        richPara([
          { text: "Discount formula: ", bold: true, size: 20, color: NAVY },
          { text: "tier_mult * composite * 0.12 * dollar_value. tier_mult ramps from 0 ($0-5) to 1.0 ($25+). Max effective discount ~12% for most volatile elite players.", size: 20 },
        ]),
        richPara([
          { text: "Grade thresholds: ", bold: true, size: 20, color: NAVY },
          { text: "Quartile-based on composite. A = bottom 25% (most consensus), D = top 25% (least). The + flag fires when ATC InterSK > 0.8.", size: 20 },
        ]),
        richPara([
          { text: "Current pool: ", bold: true, size: 20, color: NAVY },
          { text: "1,037 players (442 hitters, 595 pitchers). $3,105 total (67% hitters, 33% pitchers). Grade distribution: A: 214, B: 309, C: 290, D: 224. Players with + suffix: 190.", size: 20 },
        ]),

        // ════════════════════════════════════════════════════════
        // PART II: IN-SEASON MOVE EVALUATOR
        // ════════════════════════════════════════════════════════
        new Paragraph({ children: [new PageBreak()] }),
        partHeading("Part II: The In-Season Move Evaluator"),
        emptyLine(),
        bodyText("Once the draft is over, the game shifts. AYRL uses a blind-bid FAAB system (Free Agent Acquisition Budget) for in-season pickups: each team starts with 100 units, places secret bids on available players, and the highest bidder wins. Ties go to the team with worse standings. You also pay flat fees for drops ($25 before September 1, $10 after), IL moves ($5), and trades ($5 per player to the team sending more players)."),
        bodyText("The Move Evaluator helps you answer three questions about any proposed roster change:"),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 120, line: 300 },
          children: [
            new TextRun({ text: "How much SGP does this move gain or lose for my team?", font: "Arial", size: 22, bold: true, color: NAVY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 120, line: 300 },
          children: [
            new TextRun({ text: "Is my bid the right price?", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: " (comparing what you bid against what the player is worth)", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 120, line: 300 },
          children: [
            new TextRun({ text: "Who else is likely bidding, and how much?", font: "Arial", size: 22, bold: true, color: NAVY }),
          ],
        }),

        // ── Section 10 ─────────────────────────────────────────
        sectionHeading("10", "Move Types"),
        richPara([
          { text: "Pickup (Add/Drop): ", bold: true, color: NAVY },
          "You bid on a free agent and drop an existing player. The tool computes the SGP difference between the incoming and outgoing players across all 10 categories. The bid cost is compared against the incoming player's unit value to determine whether you are getting a bargain, paying fair price, or overpaying.",
        ]),
        richPara([
          { text: "Drop only: ", bold: true, color: NAVY },
          "You release a player without acquiring anyone. The tool shows how much SGP you lose in each category. Useful when clearing roster space before a trade or making room for an IL return.",
        ]),
        richPara([
          { text: "Trade: ", bold: true, color: NAVY },
          "You send one or more players and receive one or more players from another team. The tool evaluates both sides, showing total SGP and unit value for what you send versus what you receive. It also computes the net standings impact.",
        ]),

        // ── Section 11 ─────────────────────────────────────────
        sectionHeading("11", "How the SGP Delta Works for Moves"),
        bodyText("When you swap Player A (dropping) for Player B (picking up), the evaluator does the following:"),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [new TextRun({ text: "Looks up the blended projection for each player using the same ATC/Steamer/ZiPS blend and Depth Charts playing time from the draft tool.", font: "Arial", size: 22, color: GRAY })],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Adjusts for injury risk. ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "If the player has elevated injury risk, the tool scales down counting stats proportionally. A player projected for 600 PA with \"High\" injury risk might be evaluated as if they will get roughly 470 PA.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [new TextRun({ text: "Computes SGP for each player using the same AYRL-calibrated denominators.", font: "Arial", size: 22, color: GRAY })],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Subtracts. ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "The SGP delta in each category is Player B's SGP minus Player A's SGP. Positive = your team gets better in that category.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Computes the net standings impact ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "by overlaying the stat changes onto AYRL's actual standings snapshot.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        emptyLine(),
        calloutBox("For rate stats (AVG, ERA, WHIP), the standings impact is computed as a weighted-average shift: the tool estimates how adding or removing a player's PA or IP at their projected rate changes your team's overall rate, then re-ranks you against the league.", LTBLUE),

        // ── Section 12 ─────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("12", "Unit Value and EV (Expected Value)"),
        richPara([
          { text: "Unit value", bold: true },
          " is the in-season equivalent of the draft dollar value. It answers: \"What is this player worth in FAAB units?\" The calculation uses the same SGP framework, calibrated to the 100-unit FAAB budget rather than the $260 draft budget.",
        ]),
        richPara([
          { text: "EV (Expected Value)", bold: true },
          " is the gap between what the player is worth and what you are bidding:",
        ]),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [2400, 6960],
          rows: [
            new TableRow({ children: [headerCell("EV Result", 2400), headerCell("What It Means", 6960)] }),
            new TableRow({ children: [bodyCell("Positive EV (> +3)", 2400, {bold:true,color:"2E7D32",fill:GREEN_BG}), bodyCell("You are getting a bargain. The player is worth more than you are bidding.", 6960)] }),
            new TableRow({ children: [bodyCell("Fair value (+/- 3)", 2400, {bold:true,color:NAVY,fill:LTBLUE}), bodyCell("Your bid is in the right range. You are paying approximately what the player is worth.", 6960)] }),
            new TableRow({ children: [bodyCell("Negative EV (< -3)", 2400, {bold:true,color:"B71C1C",fill:RED_BG}), bodyCell("You are overpaying. Consider whether you truly need this specific player.", 6960)] }),
          ],
        }),
        emptyLine(),
        calloutBox("A negative-EV bid is not always wrong. Sometimes you need a specific player to fill a roster hole, and paying a premium is the cost of filling it. The EV number lets you make that decision with open eyes.", AMBER_BG),

        // ── Section 13 ─────────────────────────────────────────
        emptyLine(),
        sectionHeading("13", "Injury Risk Model"),
        richPara([
          "The draft tool displays injury risk but does not bake it into the dollar value (because the projection systems already account for it). The Move Evaluator goes further: it uses injury risk to ",
          { text: "adjust the SGP calculation for mid-season decisions", bold: true },
          ", where a player's likelihood of missing time matters more immediately.",
        ]),
        subHeading("How the Model Works"),
        bodyText("The injury risk model is a GradientBoosting machine learning model trained on baseball injury epidemiology patterns. It takes nine features as input:"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [2800, 6560],
          rows: [
            new TableRow({ children: [headerCell("Feature", 2800), headerCell("What It Captures", 6560)] }),
            new TableRow({ children: [bodyCell("IL stints", 2800, {bold:true,color:NAVY}), bodyCell("Number of recent Injured List stints (capped at 6)", 6560)] }),
            new TableRow({ children: [bodyCell("Recent IL", 2800, {bold:true,color:NAVY}), bodyCell("Whether the player had an IL stint in the past 12 months", 6560)] }),
            new TableRow({ children: [bodyCell("Position risk", 2800, {bold:true,color:NAVY}), bodyCell("Position-specific injury rates (catchers highest, middle infielders lowest)", 6560)] }),
            new TableRow({ children: [bodyCell("Age factor", 2800, {bold:true,color:NAVY}), bodyCell("Older players carry more soft-tissue risk (scales up after age 25)", 6560)] }),
            new TableRow({ children: [bodyCell("Workload", 2800, {bold:true,color:NAVY}), bodyCell("Projected PA or IP, normalized (high-workload SPs carry fatigue risk)", 6560)] }),
            new TableRow({ children: [bodyCell("Stints x workload", 2800, {bold:true,color:NAVY}), bodyCell("Interaction: repeat-injury players with high workloads compound risk", 6560)] }),
          ],
        }),
        emptyLine(),
        bodyText("The model outputs a score from 0 to 10:"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [1200, 1800, 6360],
          rows: [
            new TableRow({ children: [headerCell("Score", 1200), headerCell("Label", 1800), headerCell("What It Means", 6360)] }),
            new TableRow({ children: [bodyCell("0-2", 1200, {align:AlignmentType.CENTER,bold:true,fill:GREEN_BG}), bodyCell("Low", 1800, {bold:true,color:"2E7D32"}), bodyCell("Healthy track record, low-risk profile", 6360)] }),
            new TableRow({ children: [bodyCell("3-4", 1200, {align:AlignmentType.CENTER,bold:true,fill:LTBLUE}), bodyCell("Moderate", 1800, {bold:true,color:BLUE}), bodyCell("Some history or risk factors, but manageable", 6360)] }),
            new TableRow({ children: [bodyCell("5-6", 1200, {align:AlignmentType.CENTER,bold:true,fill:AMBER_BG}), bodyCell("Elevated", 1800, {bold:true,color:"E65100"}), bodyCell("Multiple risk factors; expect some missed time", 6360)] }),
            new TableRow({ children: [bodyCell("7-8", 1200, {align:AlignmentType.CENTER,bold:true,fill:RED_BG}), bodyCell("High", 1800, {bold:true,color:"B71C1C"}), bodyCell("Significant injury history; likely IL stint", 6360)] }),
            new TableRow({ children: [bodyCell("9-10", 1200, {align:AlignmentType.CENTER,bold:true,fill:RED_BG}), bodyCell("Severe", 1800, {bold:true,color:"B71C1C"}), bodyCell("Multi-stint history with high workload and advanced age", 6360)] }),
          ],
        }),
        emptyLine(),
        calloutBox("The injury risk score determines a playing-time discount. A player with \"High\" risk (score 7-8) has projected PA or IP reduced by roughly 22%, which reduces counting stat projections proportionally.", LTBLUE),

        // ── Section 14 ─────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("14", "Playing Time Confidence"),
        bodyText("Beyond injury risk, the tool assesses how confident we are in a player's projected playing time. A player might be healthy but still lose PA to a platoon split, minor league option, or roster crunch."),
        subHeading("Confidence Tiers"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [1800, 1600, 5960],
          rows: [
            new TableRow({ children: [headerCell("Tier", 1800), headerCell("Score", 1600), headerCell("What It Means", 5960)] }),
            new TableRow({ children: [bodyCell("High", 1800, {bold:true,color:"2E7D32",fill:GREEN_BG}), bodyCell("72-100", 1600, {align:AlignmentType.CENTER}), bodyCell("Everyday player with stable role", 5960)] }),
            new TableRow({ children: [bodyCell("Moderate", 1800, {bold:true,color:BLUE,fill:LTBLUE}), bodyCell("52-71", 1600, {align:AlignmentType.CENTER}), bodyCell("Regular starter with some risk factors", 5960)] }),
            new TableRow({ children: [bodyCell("Low", 1800, {bold:true,color:"E65100",fill:AMBER_BG}), bodyCell("35-51", 1600, {align:AlignmentType.CENTER}), bodyCell("Part-time, platoon, or rotation-bubble player", 5960)] }),
            new TableRow({ children: [bodyCell("Speculative", 1800, {bold:true,color:"B71C1C",fill:RED_BG}), bodyCell("0-34", 1600, {align:AlignmentType.CENTER}), bodyCell("Bench player, injured, or uncertain role", 5960)] }),
          ],
        }),
        emptyLine(),
        richPara([
          { text: "For hitters,", bold: true },
          " the confidence score considers: projected PA level, batting order position (1st-3rd = everyday; 7th-9th = platoon risk), gap between Depth Charts PA and blended projection PA, injury risk discount, and catcher rest patterns (~93% of projected PA).",
        ]),
        richPara([
          { text: "For pitchers,", bold: true },
          " the score considers: IP level and role, starter vs. reliever confirmation (GS/G ratio), Depth Charts IP gap, injury risk discount, and reliever volatility (saves and holds roles shift mid-season).",
        ]),

        // ── Section 15 ─────────────────────────────────────────
        sectionHeading("15", "Opponent Bid Prediction"),
        richPara([
          "This is the most experimental feature. When you are considering a pickup, it helps to know who else might bid and how aggressively. The model learns from ",
          { text: "AYRL's actual transaction history on CBS Sports", bold: true },
          ". Each \"Add\" transaction (team X signed player Y for Z units) becomes a training example.",
        ]),
        subHeading("What the Model Uses"),
        new Table({
          width: { size: 9360, type: WidthType.DXA },
          columnWidths: [2400, 6960],
          rows: [
            new TableRow({ children: [headerCell("Feature", 2400), headerCell("What It Captures", 6960)] }),
            new TableRow({ children: [bodyCell("Budget fraction", 2400, {bold:true,color:NAVY}), bodyCell("How much of the team's 100-unit budget remains (teams with more left bid higher)", 6960)] }),
            new TableRow({ children: [bodyCell("ADP score", 2400, {bold:true,color:NAVY}), bodyCell("The player's NFBC draft position (lower ADP = more desirable = higher bids)", 6960)] }),
            new TableRow({ children: [bodyCell("Ownership %", 2400, {bold:true,color:NAVY}), bodyCell("What percent of high-stakes league teams roster this player (market consensus)", 6960)] }),
            new TableRow({ children: [bodyCell("Position tier", 2400, {bold:true,color:NAVY}), bodyCell("Coarse position bucket (C, MI, CI, OF, SP, RP)", 6960)] }),
            new TableRow({ children: [bodyCell("Season timing", 2400, {bold:true,color:NAVY}), bodyCell("Month and week of season (bids escalate as playoffs approach)", 6960)] }),
            new TableRow({ children: [bodyCell("Team identity", 2400, {bold:true,color:NAVY}), bodyCell("Per-team tendencies (some AYRL teams consistently bid more aggressively)", 6960)] }),
          ],
        }),
        emptyLine(),
        calloutBox("Heuristic fallback: When insufficient training data exists (fewer than 30 transactions), the model falls back to a simple rule: predict 40% of the player's unit value, capped at the team's remaining budget.", AMBER_BG),

        // ── Section 16 ─────────────────────────────────────────
        emptyLine(),
        sectionHeading("16", "Opponent Roster Weakness Profiles"),
        richPara([
          "To understand ",
          { text: "why", italics: true },
          " a team might bid on a particular player, the evaluator also profiles each opponent's roster strengths and weaknesses.",
        ]),
        bodyText("The tool scrapes each AYRL team's current roster from CBS Sports (or reconstructs it from saved transaction history when offline). For each rostered player, it looks up their blended projection and computes their contribution in each SGP category. Then it ranks the team against the rest of the league."),
        bodyText("A team that ranks in the bottom third of the league in a category is flagged as \"weak\" in that category. The evaluator surfaces this: \"Team X: weak in SB, HR (rank 10, 8).\" This tells you that Team X has a strong incentive to bid on a player who contributes stolen bases or home runs."),

        // ── Section 17 ─────────────────────────────────────────
        sectionHeading("17", "Standings Impact"),
        bodyText("For every move, the tool shows how your standings position would shift in each affected category. This is different from the raw SGP delta: the standings impact tells you whether those SGP gains actually translate into standings points."),
        calloutBox("You might gain +2.5 SGP in home runs from a pickup. If Trade Winds is currently 3rd in HR and the team in 2nd is only 8 HR ahead, that gain is enough to move you up a spot, gaining 1 standings point. If the gap to 2nd is 50 HR, the same gain changes nothing.", LTBLUE),
        emptyLine(),
        bodyText("The tool computes this by loading the most recent AYRL standings snapshot, finding Trade Winds' current rank and the gaps to adjacent teams, applying the stat deltas from the move, and re-ranking. For trades, it handles both sides: the stats you lose from players going out and the stats you gain from players coming in."),

        // ── Section 18 ─────────────────────────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        sectionHeading("18", "How to Use the Move Evaluator"),
        subHeading("For Pickups (FAAB Bids)"),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [new TextRun({ text: "Enter the player you want to pick up and the player you would drop.", font: "Arial", size: 22, color: GRAY })],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Look at the SGP delta: ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "are you gaining more than you lose?", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Check the EV: ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "is your bid below the player's unit value?", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Review injury risk and PT confidence: ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "a player with \"Elevated\" risk and \"Low\" confidence may not deliver the projected stats.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Check opponent impact: ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "how many teams are likely bidding, and how much? If three teams are predicted to bid 15+ units, a 10-unit bid may not win.", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        new Paragraph({
          numbering: { reference: "numbers", level: 0 },
          spacing: { after: 100, line: 300 },
          children: [
            new TextRun({ text: "Look at standings impact: ", font: "Arial", size: 22, bold: true, color: NAVY }),
            new TextRun({ text: "does this move gain you standings points where you need them, or pile stats onto a category where you are already strong?", font: "Arial", size: 22, color: GRAY }),
          ],
        }),
        subHeading("For Trades"),
        bodyText("Enter the players going each direction. Compare total SGP and unit value for both sides. Focus on the net standings impact: a trade that gains 5 SGP in categories where you are already first might not help as much as a trade that gains 2 SGP in categories where you are fighting for position."),
        subHeading("General Principles"),
        bullet("Positive EV is good, but context matters.", "A +10 EV pickup in home runs does not help if you are already 1st in HR by a wide margin."),
        bullet("Injury risk and PT confidence are qualitative.", "They are not baked into the unit value (to avoid double-counting). Use them as adjustments on top of the numbers."),
        bullet("Opponent predictions improve over time.", "They become more accurate as more transaction history accumulates. Early in the season, treat them as rough guides."),

        // ── Move Evaluator Technical Notes ──────────────────────
        new Paragraph({ children: [new PageBreak()] }),
        new Paragraph({
          spacing: { before: 200, after: 200 },
          border: { bottom: { style: BorderStyle.SINGLE, size: 2, color: GRAY, space: 6 } },
          children: [new TextRun({ text: "Technical Notes (Move Evaluator)", font: "Arial", size: 28, color: GRAY, bold: true, italics: true })],
        }),
        new Paragraph({
          spacing: { after: 160 },
          children: [new TextRun({ text: "For the stats-literate reader.", font: "Arial", size: 20, color: GRAY, italics: true })],
        }),
        richPara([
          { text: "Injury model: ", bold: true, size: 20, color: NAVY },
          { text: "GradientBoosting regressor (sklearn) with StandardScaler. 200 estimators, max depth 4, LR 0.08, subsample 0.8. Trained on 3,000 synthetic profiles from injury epidemiology (Posner et al., AJSM; Conte et al.). Position risk tiers: C=5, SP=4, RP/1B/DH=3, LF/RF/3B/OF=2, SS/2B/CF=1. Persisted to models/injury_risk_model.pkl.", size: 20 },
        ]),
        richPara([
          { text: "PA/IP injury discount: ", bold: true, size: 20, color: NAVY },
          { text: "Risk 0-2.5: 1.0x. Risk 2.5-4.5: 0.95x. Risk 4.5-6.5: 0.88x. Risk 6.5-8.0: 0.78x. Risk 8.0+: 0.65x. Applied to counting stats only; rate stats not scaled.", size: 20 },
        ]),
        richPara([
          { text: "Bid model: ", bold: true, size: 20, color: NAVY },
          { text: "GradientBoosting regressor. 200 estimators, max depth 4, LR 0.08. Trained on CBS transaction history (198 rows from 2025; CV MAE: 7.26 units). Features: budget_fraction, inverted ADP, ownership_pct, position tier one-hot, closer flag, month/week normalization, per-team one-hot. Heuristic fallback: 40% of unit value.", size: 20 },
        ]),
        richPara([
          { text: "Standings impact: ", bold: true, size: 20, color: NAVY },
          { text: "Counting stats use direct addition and re-sort. Rate stats use weighted-average marginal contribution. Default mid-season estimates: 4,200 team PA, 900 team IP. Trade deltas use two-step weighted averages: remove outgoing, add incoming, solve for effective (rate, denominator) pair.", size: 20 },
        ]),
        richPara([
          { text: "Team profiling: ", bold: true, size: 20, color: NAVY },
          { text: "Roster aggregated to total SGP per category. Teams in bottom third (rank > n_teams * 2/3) flagged weak. Profiles cached to data/rosters/profiles_{year}.json; auto-invalidated when newer roster data arrives.", size: 20 },
        ]),
      ],
    },
  ],
});

// ── Write to file ──────────────────────────────────────────────────
const outPath = "/Users/johnpb89/Claude Projects/Trade Winds/move_evaluator/Trade_Winds_Draft_Methodology.docx";
Packer.toBuffer(doc).then(buffer => {
  fs.writeFileSync(outPath, buffer);
  console.log("Created: " + outPath);
  console.log("Size: " + (buffer.length / 1024).toFixed(0) + " KB");
});
