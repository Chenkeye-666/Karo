// 只排版可无损转写的行内公式。复杂 LaTeX 保持原文，题干和接口入参不做替换。
const digits = ['₀₁₂₃₄₅₆₇₈₉', '⁰¹²³⁴⁵⁶⁷⁸⁹']
const symbols = {
  times: '×', cdot: '·', div: '÷', pm: '±', le: '≤', leq: '≤', ge: '≥', geq: '≥',
  ne: '≠', neq: '≠', pi: 'π', Delta: 'Δ', delta: 'δ', alpha: 'α', beta: 'β', theta: 'θ'
}

function readableMath(text) {
  if (!text) return ''
  return text.replace(/\$\$([^$\n]+)\$\$|\$([^$\n]+)\$|\\\(([^()\n]+)\\\)/g, (original, display, inline, round) => {
    const formula = display || inline || round
    if (!/[=^_+\-*/<>\\]/.test(formula) && !/^(?:[a-zA-Z]|\d+(?:\.\d+)?)$/.test(formula)) return original
    const plain = formula
      .replace(/\\(?:[,;: ]|q?quad\b) */g, ' ')
      .replace(/\\([a-zA-Z]+)/g, (match, name) => Object.prototype.hasOwnProperty.call(symbols, name) ? symbols[name] : match)
      .replace(/([_^])(?:\{(\d+)\}|(\d)(?!\d))/g, (_, kind, group, single) =>
        (group || single).replace(/\d/g, n => digits[kind === '^' ? 1 : 0][n]))
    return /[\\{}^_]/.test(plain) ? original : plain
  })
}

module.exports = { readableMath }
