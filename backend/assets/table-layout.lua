-- Give Pandoc's ODT and LaTeX writers explicit column proportions so they
-- generate relative widths and wrapping paragraph columns, respectively.
function Pandoc(doc)
  local tbl = doc.blocks[1]
  if not tbl or tbl.t ~= 'Table' then
    error('Expected a delimited table')
  end
  local weights, total = {}, 0
  for width in pandoc.utils.stringify(doc.meta.widths):gmatch('%d+') do
    weights[#weights + 1] = tonumber(width)
    total = total + tonumber(width)
  end

  local columns = tbl.colspecs
  for i, column in ipairs(columns) do
    column[2] = weights[i] / total
  end
  tbl.colspecs = columns

  if doc.meta.headerless and #tbl.head.rows > 0 then
    local head, bodies = tbl.head, tbl.bodies
    table.insert(bodies[1].body, 1, table.remove(head.rows, 1))
    tbl.head, tbl.bodies = head, bodies
  end
  doc.blocks[1] = tbl
  return doc
end
