export interface SearchToolsInput { query?: string; namespace?: string; limit?: number; cursor?: string }
export interface SearchResultEntry { name: string; summary: string; namespace?: string; schemaHash: string }
export interface SearchToolsResult { results: SearchResultEntry[]; total: number; fallback: boolean; nextCursor?: string }

export interface DescribeToolsInput { names: string[] }
export interface ToolDescription {
  name: string
  description: string
  inputSchema: Record<string, unknown>
  outputSchema: Record<string, unknown>
  sdkExcerpt?: string
  schemaHash: string
}
export interface DescribeToolsResult { tools: ToolDescription[] }

export interface CatalogEntry { name: string; description: string }

const LEXICAL_PHRASES: readonly (readonly [string, string])[] = [
  ['正则表达式', ' regular expression '], ['通配符', ' glob wildcard '], ['工作目录', ' working directory '],
  ['待办事项', ' todo task '], ['定时任务', ' scheduled task '], ['子代理', ' subagent '],
  ['交付物', ' deliverable '], ['修订版本', ' revision '], ['推理档位', ' reasoning effort '],
  ['完成通知', ' completion notification '], ['覆盖写入', ' write replace '],
  ['读取', ' read '], ['阅读', ' read '], ['截图', ' image screenshot '], ['图片', ' image '], ['图像', ' image '],
  ['修改', ' edit update '], ['新建', ' create '], ['写入', ' write '], ['文件', ' file '], ['路径', ' path '],
  ['查找', ' find '], ['搜索', ' search '], ['内容', ' content '], ['执行', ' execute run '], ['命令', ' command '],
  ['查看', ' view read '], ['切换', ' change '], ['联网', ' web internet '], ['最新', ' current recent '],
  ['资料', ' information sources '], ['抓取', ' fetch '], ['网址', ' url '], ['网页', ' web page '],
  ['创建', ' create '], ['列出', ' list '], ['详情', ' details view '], ['更新', ' update '], ['完成', ' complete '],
  ['用户', ' user '], ['询问', ' ask question '], ['缺失', ' missing '], ['信息', ' information '],
  ['加载', ' load '], ['技能', ' skill '], ['说明', ' instructions '], ['展示', ' present show '],
  ['插件', ' plugin '], ['安装', ' install '], ['启用', ' enable '], ['目标', ' goal '], ['多轮', ' continuation rounds '],
  ['编号', ' id '], ['状态', ' status '], ['后台', ' background '], ['任务', ' task job '], ['输出', ' output '],
  ['取消', ' cancel '], ['独立', ' independent '], ['研究', ' research '], ['继承', ' inherit '],
  ['对话', ' conversation '], ['上下文', ' context '], ['代理', ' agent '], ['查询', ' inspect query '],
  ['模型', ' model '], ['发送', ' send '], ['消息', ' message '], ['等待', ' wait '], ['通知', ' notification '],
  ['编排', ' orchestrate workflow '], ['并行', ' parallel '], ['大量', ' many '], ['文本', ' text '],
  ['numbered lines', ' read line numbers '], ['source file', ' read file '], ['picture', ' image '],
  ['screenshot', ' image '], ['visually', ' image view '], ['modify', ' edit '], ['wildcard', ' glob '],
  ['internet', ' web '], ['look up', ' search '], ['recent', ' current '], ['download', ' fetch '],
  ['reminder', ' scheduled task '], ['future instant', ' scheduled time '], ['objective', ' goal '],
  ['child agent', ' subagent '], ['inherits', ' inherit '], ['cancellation', ' cancel '], ['cwd', ' working directory '],
  ['fan out', ' workflow parallel '], ['pipeline', ' workflow pipeline '], ['orchestration', ' workflow orchestrate '],
  ['publish', ' present '], ['offload', ' delegate '],
]

const STOP_WORDS = new Set([
  'a', 'an', 'and', 'another', 'as', 'at', 'by', 'for', 'from', 'in', 'into', 'it', 'its', 'me', 'of', 'on', 'one',
  'or', 'our', 'rather', 'selected', 'than', 'that', 'the', 'their', 'then', 'this', 'to', 'with', 'without', 'work',
  'no', 'such', 'tool', 'tools',
])

function normalizeLexicalText(value: string): string {
  let text = value.replace(/([a-z])([A-Z])/g, '$1 $2').toLocaleLowerCase('en-US')
  for (const [phrase, expansion] of LEXICAL_PHRASES) text = text.replaceAll(phrase, expansion)
  return text.replace(/[^a-z0-9]+/g, ' ').trim()
}

function lexicalTokens(value: string): string[] {
  return normalizeLexicalText(value).split(' ').filter(token => token.length > 0 && !STOP_WORDS.has(token))
    .map(token => token.length > 4 && token.endsWith('ies') ? token.slice(0, -3) + 'y'
      : token.length > 4 && token.endsWith('s') && !token.endsWith('ss') ? token.slice(0, -1) : token)
}

/** Shared deterministic weighted lexical ranker used by live Search and offline evaluation. */
export function rankCatalog<T extends CatalogEntry>(catalog: readonly T[], input: { query?: string; namespace?: string }): T[] {
  const query = input.query?.trim().toLocaleLowerCase('en-US') ?? ''
  const scoped = catalog.filter(tool => input.namespace === undefined || tool.name.startsWith(input.namespace + '.'))
  if (query.length === 0 || query === '*') {
    return scoped.sort((left, right) => left.name < right.name ? -1 : left.name > right.name ? 1 : 0)
  }
  // Exact technical identifiers must not fan out into every tool sharing a name prefix.
  if (!query.includes(' ') && (query.includes('_') || query.includes('.'))) {
    const identifiers = scoped.filter(tool => tool.name.toLocaleLowerCase('en-US').includes(query))
    if (identifiers.length > 0) {
      return identifiers.sort((left, right) => left.name < right.name ? -1 : left.name > right.name ? 1 : 0)
    }
  }
  const normalizedQuery = normalizeLexicalText(query)
  const queryTokens = [...new Set(lexicalTokens(query))]
  return scoped.map(tool => {
    const name = tool.name.toLocaleLowerCase('en-US')
    const description = tool.description.toLocaleLowerCase('en-US')
    const normalizedName = normalizeLexicalText(tool.name)
    const normalizedDescription = normalizeLexicalText(tool.description)
    const nameTokens = new Set(lexicalTokens(tool.name))
    const descriptionTokens = new Set(lexicalTokens(tool.description))
    let score = name.includes(query) ? 60 : description.includes(query) ? 15 : 0
    if (normalizedQuery.length > 0) {
      if (normalizedName.includes(normalizedQuery)) score += 30
      if (normalizedDescription.includes(normalizedQuery)) score += 8
    }
    for (const token of queryTokens) {
      if (nameTokens.has(token)) score += 10
      if (descriptionTokens.has(token)) score += 3
    }
    return { tool, score }
  }).filter(entry => entry.score > 0)
    .sort((left, right) => right.score - left.score || (left.tool.name < right.tool.name ? -1 : left.tool.name > right.tool.name ? 1 : 0))
    .map(entry => entry.tool)
}

/** Discovery reads the live registry; it never mutates authorization or the session surface. */
export interface DiscoveryModule {
  search(input: SearchToolsInput): Promise<SearchToolsResult>
  describe(input: DescribeToolsInput): Promise<DescribeToolsResult>
}
