// sleuth-console/console-client.js —— 常驻包里的整页「Ascend Sleuth」（client-only）
//
// 为什么单有这一页：指标与自演进读的是**全库**（`metrics/`、`proposals/`、`knowledge/`），
// 与当前会话无关。挂在 `conversation.view` 上等于"必须先开一单诊断才能看库"，而且每个会话
// 各记一份"停在哪个全局页"。整页挂在 `main` + `sidebar.panellist`：左侧多一个图标，没有会话
// 也能打开；会话里只留「诊断」一个 tab。
//
// 两个子页的组件不在这里。两个面板 apply 时把视图登记进 `SLEUTH_VIEWS`（常驻包的生成器在
// 包里建这个对象）；动态热加载路径没有它，面板会退回 `conversation.view`，这一页也就不挂载。
//
// 只读边界：渲染 RPC 读到的数据 + 给可复制指令，不在浏览器里碰文件或命令。
// 唯一写动作是知识库页的「安装/更新 DSH 插件」：经 host 的 ascend-plugins-apply 调
// scripts/plugins_sync.py（写当前 DSH profile 的插件登记与待重启标记）。

return {
  apply(ctx) {
    // 动态热加载路径没有整页容器：安静退出，面板自己注册 tab。
    if (typeof SLEUTH_VIEWS === 'undefined' || SLEUTH_VIEWS === null) return
    const slots = ctx.get('slots')
    if (slots === undefined) return

    const PANEL_ID = 'ascend-sleuth-console'
    const PANEL_LABEL = 'Ascend Sleuth'

    // 顺序即 tab 顺序，第一项是打开整页时的默认子页。
    const VIEWS = [
      { id: 'knowledge', label: '知识库' },
      { id: 'metrics', label: '指标' },
      { id: 'evolve', label: '自演进' },
      { id: 'autoclose', label: '自动收尾' },
    ]

    const styleHost = typeof styles !== 'undefined' && styles !== null ? styles : ctx.get('styles')
    const CSS = `
      .sleu-console{height:100%;box-sizing:border-box;overflow:auto;padding:18px 0 40px;
        font-family:var(--font-sans);color:var(--dsw-alias-label-primary);
        background:var(--dsw-alias-bg-layer-1)}
      .sleu-console-inner{max-width:1180px;margin:0 auto;padding:0 20px}
      .sleu-console-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap}
      .sleu-console-title{font-size:var(--t-2xl);font-weight:700;letter-spacing:.2px}
      .sleu-console-sub{margin-top:3px;font-size:var(--t-sm);color:var(--dsw-alias-label-secondary)}
      .sleu-console-tabs{display:flex;gap:18px;margin-top:14px;border-bottom:1px solid var(--hair)}
      .sleu-console-tab{appearance:none;border:0;border-bottom:2px solid transparent;background:none;
        padding:6px 2px 9px;font:inherit;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);
        cursor:pointer;transition:color .16s ease,border-color .16s ease}
      .sleu-console-tab:hover{color:var(--dsw-alias-label-primary)}
      .sleu-console-tab[data-on="1"]{color:var(--dsw-alias-label-primary);font-weight:600;border-bottom-color:var(--acc-blue)}
      .sleu-console-tab:focus-visible{outline:none;border-radius:var(--r-xs);
        box-shadow:0 0 0 3px color-mix(in srgb, var(--acc-blue) 22%, transparent)}
      .sleu-console-body{padding-top:2px}
      .sleu-console-empty{padding:20px 0;font-size:var(--t-md);color:var(--dsw-alias-label-secondary)}

      /* ── 知识库子页 ─────────────────────────────────────────────────────
         四块：读数、状态提示条、同步源、四个开关与检查间隔。配色沿用两个面板的角色
         （--c-* 文字 / --tint-* 大块底 / --hair 描边），不新增色值。 */
      .sleu-kb{padding-top:14px}
      .sleu-kb-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
      .sleu-kb-stat{padding:12px 14px;border:1px solid var(--hair);border-radius:var(--r-md);
        background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-k{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-v{margin-top:5px;font-family:var(--font-mono);font-size:var(--t-xl);font-weight:650;
        letter-spacing:-.01em;font-variant-numeric:tabular-nums}
      .sleu-kb-v.is-warn{color:var(--c-amber)}
      .sleu-kb-v.is-ok{color:var(--c-green)}
      .sleu-kb-v.is-muted{color:var(--dsw-alias-label-secondary);font-size:var(--t-lg)}
      .sleu-kb-v-unit{margin-left:4px;font-family:var(--font-sans);font-size:var(--t-tiny);
        font-weight:400;color:var(--dsw-alias-label-secondary)}
      .sleu-kb-note{margin-top:3px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-banner{display:flex;align-items:flex-start;gap:9px;margin-top:12px;padding:10px 12px;
        border:1px solid var(--hair);border-radius:var(--r-sm);font-size:var(--t-sm);
        line-height:var(--lh-base);color:var(--dsw-alias-label-secondary);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-banner.is-warn{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 34%,transparent);color:var(--c-amber)}
      .sleu-kb-banner.is-ok{background:var(--tint-green);border-color:color-mix(in srgb,var(--acc-green) 34%,transparent);color:var(--c-green)}
      .sleu-kb-banner.is-err{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 34%,transparent);color:var(--c-red)}
      .sleu-kb-bmain{min-width:0;flex:1}
      .sleu-kb-bdot{width:7px;height:7px;margin-top:5px;flex:0 0 auto;border-radius:var(--r-pill);background:currentColor}
      .sleu-kb-bhint{margin-top:3px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-bdetail{margin-top:5px;font-family:var(--font-mono);font-size:var(--t-tiny);
        color:var(--dsw-alias-label-secondary);overflow-wrap:anywhere;white-space:pre-wrap}
      .sleu-kb-bact{flex:0 0 auto}
      .sleu-kb-cmd{display:inline-block;margin-top:5px;padding:2px 6px;border:1px solid var(--hair);
        border-radius:var(--r-xs);background:var(--dsw-alias-bg-layer-1);font-family:var(--font-mono);
        font-size:var(--t-tiny);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-card{margin-top:12px;padding:14px 16px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}
      .sleu-kb-card-t{font-size:var(--t-lg);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-card-sub{margin-top:2px;font-size:var(--t-sm);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-row{display:flex;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-top:12px}
      .sleu-kb-field{display:flex;flex-direction:column;gap:4px;min-width:0}
      .sleu-kb-field>label{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-select{appearance:none;min-width:150px;max-width:100%;padding:6px 10px;
        border:1px solid var(--hair);border-radius:var(--r-sm);background:var(--dsw-alias-bg-layer-2);
        color:var(--dsw-alias-label-primary);font:inherit;font-size:var(--t-md)}
      .sleu-kb-select:disabled{opacity:.55;cursor:not-allowed}
      .sleu-kb-hint{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);padding-bottom:7px}
      .sleu-kb-dirty{margin-top:10px;font-size:var(--t-tiny);color:var(--c-amber)}
      .sleu-kb-empty{padding:12px 0 2px;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);
        line-height:var(--lh-prose)}
      .sleu-kb-switch-row{display:flex;align-items:flex-start;justify-content:space-between;gap:18px;padding:12px 0;
        border-top:1px solid var(--hair)}
      .sleu-kb-switch-row:first-child{padding-top:0;border-top:0}
      .sleu-kb-switch-main{min-width:0}
      .sleu-kb-switch-t{font-size:var(--t-md);font-weight:600;color:var(--dsw-alias-label-primary)}
      .sleu-kb-switch-d{margin-top:4px;max-width:620px;font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);line-height:var(--lh-base)}
      .sleu-kb-switch-src{margin-top:5px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-switch{position:relative;flex:0 0 auto;width:38px;height:22px;margin-top:2px;padding:0;
        border:1px solid var(--hair);border-radius:var(--r-pill);background:var(--dsw-alias-bg-layer-2);
        cursor:pointer;transition:background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)}
      .sleu-kb-switch::after{content:'';position:absolute;top:2px;left:2px;width:16px;height:16px;
        border-radius:var(--r-pill);background:#fff;box-shadow:var(--elev-1);
        transition:transform var(--m-fast) var(--e-out)}
      .sleu-kb-switch[aria-checked="true"]{background:var(--acc-blue);border-color:var(--acc-blue)}
      .sleu-kb-switch[aria-checked="true"]::after{transform:translateX(16px)}
      .sleu-kb-switch:disabled{opacity:.5;cursor:not-allowed}
      .sleu-kb-foot{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-code{padding:1px 6px;border:1px solid var(--hair);border-radius:var(--r-xs);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny)}
      /* 页脚常驻的归属仓行：只读时是一行事实，点「修改」在同排展开远端下拉。 */
      .sleu-kb-idrow{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-id{overflow-wrap:anywhere}
      .sleu-kb-idrow.is-warn .sleu-kb-id{color:var(--c-amber)}
      .sleu-kb-spin{display:inline-block;width:10px;height:10px;margin-right:6px;box-sizing:border-box;
        border:1.5px solid currentColor;border-right-color:transparent;border-radius:var(--r-pill);
        vertical-align:-1px;animation:sleu-kb-rot .9s linear infinite}
      @keyframes sleu-kb-rot{to{transform:rotate(360deg)}}
      /* 提示条里的 spinner：与按钮里的 .sleu-kb-spin 同一圈线，只是按提示条的基线对齐。 */
      .sleu-kb-bspin{width:10px;height:10px;margin-top:5px;flex:0 0 auto;box-sizing:border-box;
        border:1.5px solid currentColor;border-right-color:transparent;border-radius:var(--r-pill);
        animation:sleu-kb-rot .9s linear infinite}
      /* DSH 插件块：同步区下方常驻一行状态 + 按钮，明细可展开。 */
      .sleu-kb-plugins{margin-top:12px;padding:12px 14px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-1);box-shadow:var(--elev-1)}
      .sleu-kb-plugins-head{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
      .sleu-kb-plugins-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-plugins-sum{font-size:var(--t-sm);color:var(--dsw-alias-label-secondary);line-height:var(--lh-base)}
      .sleu-kb-plugins-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:9px}
      .sleu-kb-plugins-fold{appearance:none;border:0;background:none;padding:0;font:inherit;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);cursor:pointer}
      .sleu-kb-plugins-fold:hover{color:var(--c-blue)}
      .sleu-kb-plugins-list{margin:8px 0 0;padding-left:18px;font-size:var(--t-sm);
        line-height:var(--lh-base);color:var(--dsw-alias-label-primary)}
      .sleu-kb-plugins-list li{margin-top:4px}
      .sleu-kb-plugins-msg{margin-top:8px;font-size:var(--t-sm);line-height:var(--lh-base);
        color:var(--dsw-alias-label-secondary)}
      .sleu-kb-plugins-msg.is-ok{color:var(--c-green)}
      .sleu-kb-plugins-msg.is-warn{color:var(--c-amber)}
      .sleu-kb-plugins-msg.is-err{color:var(--c-red)}
      .sleu-kb-plugins-pending{margin-top:8px;padding:8px 10px;border-radius:var(--r-sm);
        background:var(--tint-amber);color:var(--c-amber);font-size:var(--t-sm);line-height:var(--lh-base)}
      /* 加载中：页面结构照常出，只有读数是占位条。占位条沿用两个面板的 .sleu-skel（同一套微光），
         这里只定对齐，不另起一套动效。 */
      .sleu-kb-bar{display:inline-block;vertical-align:middle}
      /* 读数到位时淡入一次：只在「加载中 → 有数据」那一次触发，动作后的刷新不重播。 */
      .sleu-kb.is-ready .sleu-kb-v,.sleu-kb.is-ready .sleu-kb-banner{animation:sleu-kb-in var(--m-base) var(--e-out)}
      @keyframes sleu-kb-in{from{opacity:0}to{opacity:1}}
      @media (prefers-reduced-motion: reduce){
        .sleu-console,.sleu-console *{transition-duration:.001ms !important;animation-duration:.001ms !important;animation-delay:0ms !important}
      }

      /* ── 知识库条目视图 ─────────────────────────────────────────────────
         分段控件、筛选 chips、列表行（id mono + 评分右对齐 + 两行截断标题 + 徽标）、
         分页与状态行。配色沿用面板角色：interrupt 红 / precision 紫 / performance 蓝，
         来源徽标用欠账琥珀（外部导入）与可复用绿（诊断沉淀）。 */
      .sleu-kb-seg{display:inline-flex;margin-top:14px;padding:3px;gap:2px;border:1px solid var(--hair);
        border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-seg button{appearance:none;border:0;background:none;padding:6px 16px;border-radius:var(--r-sm);
        font:inherit;font-size:var(--t-md);color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:background-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out)}
      .sleu-kb-seg button:hover{color:var(--dsw-alias-label-primary)}
      .sleu-kb-seg button[data-on="1"]{background:var(--dsw-alias-bg-layer-1);color:var(--dsw-alias-label-primary);
        font-weight:600;box-shadow:var(--elev-1)}
      .sleu-kb-seg-count{margin-left:7px;padding:1px 7px;border-radius:var(--r-pill);font-size:var(--t-tiny);
        font-weight:600;background:color-mix(in srgb,var(--acc-blue) 14%,transparent);color:var(--c-blue)}
      .sleu-kb-search{display:flex;align-items:center;gap:8px;margin-top:12px;padding:8px 12px;
        border:1px solid var(--hair);border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-search:focus-within{border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent)}
      .sleu-kb-search input{flex:1;min-width:0;border:0;background:none;font:inherit;font-size:var(--t-md);
        color:var(--dsw-alias-label-primary);outline:none}
      .sleu-kb-search input::placeholder{color:var(--dsw-alias-label-secondary)}
      .sleu-kb-search kbd{padding:1px 6px;border:1px solid var(--hair);border-radius:var(--r-xs);
        font-family:var(--font-mono);font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-chips{display:flex;gap:6px;flex-wrap:wrap;margin-top:8px}
      .sleu-kb-chip{appearance:none;border:1px solid var(--hair);background:var(--dsw-alias-bg-layer-1);
        padding:3px 12px;border-radius:var(--r-pill);font:inherit;font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:border-color var(--m-fast) var(--e-out),color var(--m-fast) var(--e-out),background-color var(--m-fast) var(--e-out)}
      .sleu-kb-chip:hover{color:var(--dsw-alias-label-primary)}
      .sleu-kb-chip[data-on="1"]{border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent);
        background:color-mix(in srgb,var(--acc-blue) 10%,transparent);color:var(--c-blue);font-weight:600}
      .sleu-kb-group{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:18px}
      .sleu-kb-sortctl{display:flex;align-items:center;gap:6px}
      .sleu-kb-group-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-group-n{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      /* 可折叠组头（最近入库）：整行可点，箭头随开合转。按钮 reset 后沿用组头排版。 */
      .sleu-kb-fold{display:flex;align-items:baseline;gap:8px;appearance:none;border:0;background:none;
        padding:0;font:inherit;cursor:pointer;text-align:left}
      .sleu-kb-fold:focus-visible{outline:none;border-radius:var(--r-xs);
        box-shadow:0 0 0 3px color-mix(in srgb, var(--acc-blue) 22%, transparent)}
      .sleu-kb-fold:hover .sleu-kb-group-t{color:var(--c-blue)}
      .sleu-kb-fold-arrow{display:inline-block;width:12px;color:var(--dsw-alias-label-secondary);
        transition:transform var(--m-fast) var(--e-out)}
      .sleu-kb-fold[aria-expanded="true"] .sleu-kb-fold-arrow{transform:rotate(0deg)}
      .sleu-kb-item{padding:11px 2px;border-bottom:1px solid var(--hair);cursor:pointer}
      .sleu-kb-item:hover .sleu-kb-item-id{color:var(--c-blue)}
      .sleu-kb-item-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
      .sleu-kb-item-id{font-family:var(--font-mono);font-size:var(--t-sm);font-weight:600;
        color:var(--dsw-alias-label-primary);transition:color var(--m-fast) var(--e-out)}
      .sleu-kb-item-score{font-family:var(--font-mono);font-size:var(--t-sm);
        color:var(--dsw-alias-label-secondary);font-variant-numeric:tabular-nums}
      .sleu-kb-item-title{margin-top:3px;font-size:var(--t-md);line-height:var(--lh-base);
        color:var(--dsw-alias-label-primary);
        display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
      .sleu-kb-badges{display:flex;gap:6px;flex-wrap:wrap;margin-top:7px}
      .sleu-kb-badge{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:var(--r-pill);
        font-size:var(--t-tiny);border:1px solid var(--hair);color:var(--dsw-alias-label-secondary);
        background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-badge i{width:6px;height:6px;border-radius:var(--r-pill);background:var(--acc-gray);flex:0 0 auto}
      .sleu-kb-badge.is-interrupt i{background:var(--acc-red)}
      .sleu-kb-badge.is-precision i{background:var(--acc-purple)}
      .sleu-kb-badge.is-performance i{background:var(--acc-blue)}
      /* 细分（框架/域）主徽标：实底蓝 tint、加粗——案例最重要的归属信息 */
      .sleu-kb-badge.is-sub{background:color-mix(in srgb,var(--acc-blue) 12%,transparent);
        border-color:color-mix(in srgb,var(--acc-blue) 40%,transparent);color:var(--c-blue);font-weight:700}
      /* 性质徽标带浅底：与点色同源的 tint */
      .sleu-kb-badge.is-interrupt{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 34%,transparent);color:var(--c-red)}
      .sleu-kb-badge.is-precision{background:var(--tint-purple);border-color:color-mix(in srgb,var(--acc-purple) 34%,transparent);color:var(--c-purple)}
      .sleu-kb-badge.is-performance{background:var(--tint-blue);border-color:color-mix(in srgb,var(--acc-blue) 34%,transparent);color:var(--c-blue)}
      .sleu-kb-badge.is-interrupt i,.sleu-kb-badge.is-precision i,.sleu-kb-badge.is-performance i{background:currentColor}
      /* 行动信号：数据风险红 / 需重启琥珀 */
      .sleu-kb-badge.is-sev-data-loss-risk{background:var(--tint-red);border-color:color-mix(in srgb,var(--acc-red) 40%,transparent);color:var(--c-red);font-weight:700}
      .sleu-kb-badge.is-sev-service-affecting{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 40%,transparent);color:var(--c-amber)}
      /* 兼容版本：mono 小字 */
      .sleu-kb-badge.is-compat{font-family:var(--font-mono)}
      /* chips 行首维度标签 */
      .sleu-kb-chips-label{flex:0 0 auto;width:32px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);
        padding-top:3px}
      .sleu-kb-badge.is-source-import{background:var(--tint-amber);border-color:color-mix(in srgb,var(--acc-amber) 34%,transparent);color:var(--c-amber)}
      .sleu-kb-badge.is-source-diag{background:var(--tint-green);border-color:color-mix(in srgb,var(--acc-green) 34%,transparent);color:var(--c-green)}
      .sleu-kb-pager{display:flex;align-items:center;gap:10px;margin-top:14px}
      .sleu-kb-pager-n{font-size:var(--t-sm);color:var(--dsw-alias-label-secondary);font-variant-numeric:tabular-nums}
      .sleu-kb-status{display:flex;align-items:center;gap:7px;margin-top:12px;
        font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-status i{width:6px;height:6px;border-radius:var(--r-pill);flex:0 0 auto;background:var(--acc-gray)}
      .sleu-kb-status.is-ok i{background:var(--acc-green)}
      .sleu-kb-status.is-stale i{background:var(--acc-amber)}
      .sleu-kb-meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px 16px;margin-top:12px;
        padding:12px 14px;border:1px solid var(--hair);border-radius:var(--r-md);background:var(--dsw-alias-bg-layer-2)}
      .sleu-kb-meta-k{font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-meta-v{margin-top:2px;font-size:var(--t-sm);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-sec{margin-top:16px}
      .sleu-kb-sec-t{font-size:var(--t-md);font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-pre{margin-top:8px;padding:10px 12px;border:1px solid var(--hair);border-radius:var(--r-sm);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny);
        line-height:var(--lh-base);color:var(--dsw-alias-label-primary);overflow-wrap:anywhere;white-space:pre-wrap}
      .sleu-kb-sec-n{margin-top:2px;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary)}
      .sleu-kb-diag{margin:8px 0 0;padding-left:20px;font-size:var(--t-sm);line-height:var(--lh-base);color:var(--dsw-alias-label-primary)}
      .sleu-kb-diag li{margin-top:6px}
      .sleu-kb-back{margin-top:4px}
      .sleu-kb-inline-code{padding:1px 5px;border:1px solid var(--hair);border-radius:var(--r-xs);
        background:var(--dsw-alias-bg-layer-2);font-family:var(--font-mono);font-size:var(--t-tiny);
        color:var(--dsw-alias-label-primary);overflow-wrap:anywhere}
      .sleu-kb-md strong{font-weight:700;color:var(--dsw-alias-label-primary)}
      .sleu-kb-pre-wrap{position:relative}
      .sleu-kb-pre-copy{position:absolute;top:6px;right:8px;appearance:none;border:1px solid var(--hair);
        border-radius:var(--r-xs);background:var(--dsw-alias-bg-layer-1);padding:2px 9px;
        font:inherit;font-size:var(--t-tiny);color:var(--dsw-alias-label-secondary);cursor:pointer;
        transition:color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)}
      .sleu-kb-pre-copy:hover{color:var(--c-blue);border-color:color-mix(in srgb,var(--acc-blue) 45%,transparent)}
      .sleu-mono{font-family:var(--font-mono);font-variant-numeric:tabular-nums}
    `
    let cssDisposer = null
    if (styleHost !== undefined && styleHost !== null && typeof styleHost.insert === 'function') {
      cssDisposer = styleHost.insert(CSS)
    }

    // 图标与 dsh-plugins/sleuth-console/icon.svg 同形（render_check 会逐条比对 path 数据）：
    // 方框取芯片的形，里面一条体检读数线——读的是全库健康，不是某一单的轨迹。
    function ConsoleIcon(props) {
      const size = props && typeof props.size === 'number' ? props.size : 18
      return React.createElement('svg', {
        viewBox: '0 0 24 24', width: size, height: size, fill: 'none',
        stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round',
        'aria-hidden': 'true',
      },
        React.createElement('rect', { x: 3.6, y: 3.6, width: 16.8, height: 16.8, rx: 5 }),
        React.createElement('path', { d: 'M6.4 12h2.1l1.5-3.1 2.3 6.2 1.5-3.1h3.8' }),
      )
    }

    // ── 知识库子页 ────────────────────────────────────────────────────────────
    //
    // 读数全部由 host 的 `ascend-kb-sync-*` 与 `ascend-plugins-*` 端点给：脚本产出，面板不读文件、不碰 git。
    // 打开本页只跑 `--show` / `--status`（读本机状态，不 fetch 远端）；点「立即同步」才跑 `--merge`，
    // 点「安装/更新 DSH 插件」才跑 `--apply`。
    // 失败按原因给一句中文（无远端 / 超时 / 非检出 / 工作区不干净……），内部错误码不上屏。
    const KB_SETTINGS_PATH = '.local/settings.json'
    const KB_REASON = {
      E_NO_SCRIPT: '本机检出里没有同步脚本 scripts/kb_sync.py',
      E_NOT_GIT: '当前目录不是 git 检出',
      E_NO_REMOTE: '本机没有这个远端',
      E_NETWORK: '连不上远端',
      E_CREDENTIAL: '拿不到 git 凭据（SSH 主机密钥校验失败或密钥不可用，或 https 认证失败）',
      E_TIMEOUT: '请求超时',
      E_DIRTY: '工作区有未提交改动',
      E_UNTRACKED: '本地有未跟踪的同名文件或目录会挡住合并',
      E_NOT_FF: '本地提交不能快进',
      E_WORKTREE: '当前在 worktree 里',
      E_PERM: '当前会话不能写仓库',
      E_UNSUPPORTED: '本机脚本还不支持这个操作',
      E_BAD_OUTPUT: '脚本输出不是 JSON',
      E_NO_CWD: '解析不到仓库目录',
      E_SHELL: 'shell 服务不可用',
      E_PYTHON: '找不到 Python 3 解释器',
      E_ARGS: '远端或分支名不完整',
      E_LOCK: '远端的引用锁被占用',
      E_DISABLED: '同步已关闭（个人设置）',
      E_OFFLINE: '离线部署',
      E_BRANCH: '当前不在配置分支上',
      E_MERGE_IN_PROGRESS: '上一次合并还没结束',
      E_AUTO_MERGE_OFF: '自动合并已关闭',
      E_SAME_REPO: '同步源与归属仓不同源',
      E_IDENTITY: '归属仓解析不到，未自动合并',
      E_FETCH: '拉取失败',
      E_CAS: '设置文件刚被改过，刷新后重试',
      E_SCRIPT: '本机脚本报错',
    }
    function kbReasonOf(r) {
      if (!r) return '本机脚本报错'
      const key = String(r.code || r.reason_code || '')
      if (KB_REASON[key]) return KB_REASON[key]
      const msg = String(r.message || r.reason || '').trim()
      if (msg) return msg.replace(/[。！？]$/, '')
      return '本机脚本报错'
    }
    // 失败后给一条能立刻做的动作。只对"读者能处理"的原因给，其余只说原因。
    function kbHintFor(code) {
      if (code === 'E_NO_SCRIPT') return '先更新检出；脚本到位后重开本页。'
      if (code === 'E_NOT_GIT') return '在仓库根目录打开面板。'
      if (code === 'E_PYTHON') return '装好 Python 3，并确保在 PATH 里。'
      if (code === 'E_TIMEOUT') return '检查网络与 git 凭据后重试。'
      if (code === 'E_NETWORK') return '检查网络与代理；修好后点「立即同步」重试。'
      if (code === 'E_FETCH') return '检查网络与 git 凭据；修好后点「立即同步」重试。'
      if (code === 'E_CREDENTIAL') {
        return '检查 git 凭据（SSH 密钥、known_hosts）；后台检查可在下方打开「后台检查用完全权限」。'
      }
      if (code === 'E_SKIPPED') return '过一会儿再点「立即同步」。'
      if (code === 'E_NO_REMOTE') return '在仓库根目录执行 git remote add <名字> <地址>，再刷新本页。'
      if (code === 'E_DIRTY') return '先提交或 git stash，再点「立即同步」。'
      if (code === 'E_UNTRACKED') return '把这些文件移走或提交后，再点「立即同步」。'
      if (code === 'E_NOT_FF') return '本地提交不能快进；处理后再同步。'
      if (code === 'E_WORKTREE') return '在 worktree 里不自动合并；回主检出再试。'
      if (code === 'E_SAME_REPO') return '把同步源设为归属仓，或把同步源换到与归属仓同源的远端。'
      if (code === 'E_IDENTITY') return '改回 origin（默认），或把该远端补回来。'
      return ''
    }
    function kbShortRev(v) {
      const s = String(v || '').trim()
      if (!s) return ''
      return s.length > 9 ? s.slice(0, 7) : s
    }
    function kbPad(n) { return String(n).padStart(2, '0') }
    // 「上次核对」与「上次使用」共用：当天与昨天带时刻，更早给日期。
    function kbStamp(value) {
      if (!value) return ''
      const t = new Date(value).getTime()
      if (isNaN(t)) return ''
      const d = new Date(t)
      const hm = kbPad(d.getHours()) + ':' + kbPad(d.getMinutes())
      const now = new Date()
      const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
      if (t >= today) return '今天 ' + hm
      if (t >= today - 86400000) return '昨天 ' + hm
      return d.getFullYear() + '-' + kbPad(d.getMonth() + 1) + '-' + kbPad(d.getDate())
    }
    // 距离上一次核对多久。超过 7 天转日期：'93 天前' 读不出是哪一天。
    function kbAgo(value) {
      if (!value) return ''
      const t = new Date(value).getTime()
      if (isNaN(t)) return ''
      const diff = Math.max(0, Date.now() - t)
      const m = Math.floor(diff / 60000)
      if (m < 1) return '刚刚'
      if (m < 60) return m + ' 分钟前'
      const h = Math.floor(m / 60)
      if (h < 24) return h + ' 小时前'
      const d = Math.floor(h / 24)
      if (d > 7) return kbStamp(value)
      return d + ' 天前'
    }
    // 检查间隔的可选项（分钟）：默认 30。设置里是别的整数（命令行写的）时照实显示，
    // 不静默换成 30——那会让下次保存把读者的设置改掉。
    const KB_CHECK_MINUTES = [15, 30, 60, 120]
    function kbCheckMinutesOf(value) {
      const n = Number(value)
      return Number.isInteger(n) && n >= 5 && n <= 720 ? n : 30
    }
    // 草稿：界面上的选择与开关。配置没读到就按"都没开"显示，不假装是默认值；
    // 提醒检查例外：脚本的缺省是开，缺字段时按生效值显示为开。
    function kbDraftOf(payload) {
      const sync = payload && payload.sync && payload.sync.ok === true ? payload.sync.data : null
      const targets = payload && payload.targets && payload.targets.ok === true ? payload.targets.data : null
      const cfg = sync && sync.config ? sync.config : null
      const rec = targets && targets.recommendation ? targets.recommendation : null
      const target = targets && targets.target ? targets.target : null
      const remote = (sync && sync.remote) || (cfg && cfg.remote) || (rec && rec.remote)
        || (target && target.remote) || ''
      const branch = (sync && sync.branch) || (cfg && cfg.branch) || (rec && rec.base)
        || (target && target.base) || ''
      return {
        remote: String(remote || ''),
        branch: String(branch || ''),
        autoCheck: !!(cfg && cfg.auto_check),
        autoMerge: !!(cfg && cfg.auto_merge),
        checkEnabled: !(cfg && cfg.check_enabled === false),
        // 后台检查默认以完全权限跑；缺字段按默认（开），不把旧设置读成受限档。
        checkFullAccess: !(cfg && cfg.check_full_access === false),
        checkMinutes: kbCheckMinutesOf(cfg && cfg.check_minutes),
      }
    }
    // 合并/保存的结果 → 一条提示。成功要给到"到了哪一版、从哪一版来、差多少"。
    function kbMergeFlash(r) {
      // 旧脚本被失败缓存挡下：这次没有 fetch，不是同步失败，用提示而不是错误。
      if (r && r.ok !== true && r.code === 'E_SKIPPED') {
        return { kind: 'warn', code: 'E_SKIPPED', text: '上次失败还在 10 分钟缓存里，本次没有重试。',
          hint: kbHintFor('E_SKIPPED'), detail: r.detail ? String(r.detail) : '' }
      }
      if (!r || r.ok !== true) {
        return { kind: 'err', code: (r && r.code) || '', text: '同步失败：' + kbReasonOf(r) + '。',
          hint: kbHintFor(r && r.code), detail: r && r.detail ? String(r.detail) : '' }
      }
      if (r.merged === false) {
        const why = r.reason_text ? String(r.reason_text).replace(/[。！？]$/, '') : kbReasonOf({ code: r.reason_code })
        if (!r.reason_code && !r.reason_text) {
          return { kind: 'ok', code: '', text: '已经是最新，没有要合并的提交。' }
        }
        // 来源有三种：自动归档目录以外的同名文件、清单超限、归档失败。下一步不同，分开说。
        if (r.reason_code === 'E_UNTRACKED') {
          const blockedPaths = Array.isArray(r.blocking_paths) ? r.blocking_paths : []
          const moved = Array.isArray(r.rescued) && r.rescued.length
            ? ' 已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。' : ''
          if (r.archive_error) {
            return { kind: 'warn', code: 'E_UNTRACKED',
              text: '没有自动合并：归档本地未入库信号失败。' + moved,
              hint: '检查 .local/kb-sync-archive 的写权限后重试。',
              detail: '归档失败：' + String(r.archive_error) }
          }
          if (r.collisions_truncated) {
            return { kind: 'warn', code: 'E_UNTRACKED',
              text: '没有自动合并：未跟踪同名文件超过上限。',
              hint: '先在终端跑 python3 scripts/kb_sync.py --show 看清单。' }
          }
          return { kind: 'warn', code: 'E_UNTRACKED',
            text: '没有自动合并：本地有' + (blockedPaths.length ? ' ' + blockedPaths.length + ' 个' : '')
              + '未跟踪的同名文件或目录会挡住合并。',
            hint: kbHintFor('E_UNTRACKED'), detail: blockedPaths.join('\n') }
        }
        const moved = Array.isArray(r.rescued) && r.rescued.length
          ? ' 已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。' : ''
        return { kind: 'warn', code: r.reason_code ? String(r.reason_code) : '',
          text: '没有自动合并：' + why + '。' + moved,
          hint: '处理工作区或本地提交后，再点「立即同步」。' }
      }
      const to = kbShortRev(r.merged_rev)
      const from = kbShortRev(r.previous_rev)
      const behind = typeof r.behind === 'number' ? r.behind : null
      let text = '已同步'
      if (to) text += '到 v' + to
      if (from || behind !== null) {
        const inner = []
        if (from) inner.push('原 v' + from)
        if (behind !== null) inner.push('落后 ' + behind + ' 个提交')
        text += '（' + inner.join('，') + '）'
      }
      text += '。知识立即生效；流程文件下次会话生效。'
      // 面板代码也是这份检出的一部分：界面改动刷新页面就能加载，宿主半有没有改静态分不出，
      // 所以按实际情况提示；从插件页装的那一份不是仓库副本，要先重装。
      if (r.surface && Number(r.surface.panel) > 0) text += '面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH；从插件页装的要先重装。'
      // 合并前归档掉的本机文件：回执里说清数量与目录，读者知道去哪找。
      if (Array.isArray(r.rescued) && r.rescued.length) {
        text += '已归档 ' + r.rescued.length + ' 个本地未入库信号到 ' + r.archive_dir + '。'
      }
      return { kind: 'ok', code: '', text: text, hint: '回滚：git reset --hard ORIG_HEAD' }
    }

    const KB_BTN = {
      border: '1px solid var(--hair)', borderRadius: 'var(--r-sm)', padding: '5px 12px',
      font: 'inherit', fontSize: 'var(--t-tiny)', fontWeight: 600, cursor: 'pointer',
      background: 'transparent', color: 'var(--dsw-alias-label-secondary)',
      transition: 'background-color var(--m-fast) var(--e-out),border-color var(--m-fast) var(--e-out)',
    }
    const KB_BTN_PRIMARY = Object.assign({}, KB_BTN, {
      border: '1px solid transparent', fontWeight: 700,
      background: 'linear-gradient(135deg,var(--btn-blue-a),var(--btn-blue-b))',
      color: '#fff', boxShadow: '0 1px 3px rgba(37,99,235,.3)',
    })

    function KbStat(props) {
      return React.createElement('div', { className: 'sleu-kb-stat' },
        React.createElement('div', { className: 'sleu-kb-k' }, props.label),
        React.createElement('div', { className: 'sleu-kb-v' + (props.tone ? ' is-' + props.tone : '') },
          props.value,
          props.unit ? React.createElement('span', { className: 'sleu-kb-v-unit' }, props.unit) : null),
        props.note ? React.createElement('div', { className: 'sleu-kb-note' }, props.note) : null,
      )
    }

    // 加载中的占位条：顶替读数的位置，尺寸照真读数给，数据到位时不跳版。
    function KbBar(props) {
      return React.createElement('span', {
        className: 'sleu-kb-bar sleu-skel', 'aria-hidden': 'true',
        style: { width: props.width, height: props.height },
      })
    }

    function KbBanner(props) {
      // key 从 props 透到根节点：KbBanner 是直接调用的函数，props.key 原样传进来，createElement
      // 把它取作根元素的 key。两条提示条同屏时它们是同一个数组里的元素，真实 React 要求数组元素带 key。
      return React.createElement('div', { key: props.key, className: 'sleu-kb-banner is-' + (props.kind || 'muted'), role: 'status' },
        props.pending
          ? React.createElement('span', { className: 'sleu-kb-bspin', 'aria-hidden': 'true' })
          : React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
        React.createElement('div', { className: 'sleu-kb-bmain' },
          React.createElement('div', null, props.text),
          props.hint ? React.createElement('div', { className: 'sleu-kb-bhint' }, props.hint) : null,
          props.cmd ? React.createElement('code', { className: 'sleu-kb-cmd' }, props.cmd) : null,
          props.detail ? React.createElement('div', { className: 'sleu-kb-bdetail' }, props.detail) : null,
        ),
        props.action ? React.createElement('div', { className: 'sleu-kb-bact' }, props.action) : null,
      )
    }

    // 开关用 button + role=switch：与上下文的按钮同一套键盘行为，不引入新的表单控件。
    function KbSwitch(props) {
      const checked = !!props.checked
      return React.createElement('button', {
        type: 'button',
        role: 'switch',
        'aria-checked': checked ? 'true' : 'false',
        'aria-label': props.label,
        disabled: !!props.disabled,
        className: 'sleu-kb-switch',
        onClick: () => { if (!props.disabled && typeof props.onChange === 'function') props.onChange(!checked) },
      })
    }

    // 同步页读数的进程内缓存（15 秒）：切 tab 回来不重跑三个子进程。按会话键控——
    // 换会话（换检出）不能拿上一个会话的读数充数。
    let KB_SHOW_MEM = { at: 0, sid: null, payload: null }
    const KB_SHOW_MEM_TTL = 15000

    function KnowledgeView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null
      const [status, setStatus] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [loadError, setLoadError] = React.useState(null)
      const [draft, setDraft] = React.useState(null)
      const [dirty, setDirty] = React.useState(false)
      const [busy, setBusy] = React.useState('')
      const [flash, setFlash] = React.useState(null)
      const [identityEdit, setIdentityEdit] = React.useState(false)
      const [identityPick, setIdentityPick] = React.useState('')
      // DSH 插件块：状态由 host 的 ascend-plugins-status 给，安装/更新走 ascend-plugins-apply。
      const [plugins, setPlugins] = React.useState(null)
      const [pluginsLoading, setPluginsLoading] = React.useState(true)
      const [pluginsError, setPluginsError] = React.useState(null)
      const [pluginsBusy, setPluginsBusy] = React.useState('')
      const [pluginsFlash, setPluginsFlash] = React.useState(null)
      const [pluginsOpen, setPluginsOpen] = React.useState(false)

      // 重读请求的序号：只有最后发出的那一条能结束加载中。两条重读叠在一起（换会话时上一条
      // 还没回）时，先回来的那条不能提前放开锁，也不能把旧读数写回页面。
      const [seq] = React.useState(() => ({ n: 0 }))
      // 首屏读数回来之前不换整页：页面结构照常出，只有读数是占位条，提示条说「正在读取」。
      // 动作之后的刷新都走 silent：保留已有读数、结果提示与卡片，原地换新。同步进行中也不回占位——
      // 按钮与 aria-busy 表达"正在做"。
      const adopt = React.useCallback((payload, keepDraft) => {
        setStatus(payload)
        setDraft((prev) => (keepDraft && prev ? prev : kbDraftOf(payload)))
        setDirty((prev) => (keepDraft ? prev : false))
      }, [])
      // 重读中：手上已有上次读数（落盘缓存），页面照常显示，只在提示条标「刷新中」。
      const [refreshing, setRefreshing] = React.useState(false)
      const [staleAt, setStaleAt] = React.useState('')
      // 重读失败但读数还在：提示条给出原因与「重试」，不清空页面。
      const [refreshError, setRefreshError] = React.useState(null)
      // 上次同步读数的落盘时间（kb_sync --cached）：首屏加载期间先在提示条标「刷新中」，
      // 让进页的人在骨架条之外先看到「有过读数、正在更新」。
      const [preAt, setPreAt] = React.useState('')
      // 重读完成后的落点（公共）：更新读数与记忆缓存。force 表示动作（同步/保存）之后的
      // 刷新——动作改了仓库状态，15 秒记忆缓存必须作废。
      const finishShow = React.useCallback((id, payload, keepDraft) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        if (id !== seqObj.n) return
        KB_SHOW_MEM = { at: Date.now(), sid: sessionId, payload: payload }
        adopt(payload, !!keepDraft); setLoading(false); setLoadError(null)
        setRefreshing(false); setRefreshError(null); setStaleAt(''); setPreAt('')
      }, [adopt, seq])
      const readFull = React.useCallback((id, withSkeleton, keepDraft) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        if (withSkeleton) setLoading(true)
        return host.call('ascend-kb-sync-show', { sessionId })
          .then((payload) => finishShow(id, payload, keepDraft))
          .catch((e) => {
            if (id !== seqObj.n) return
            const msg = String((e && e.message) || e)
            // 手上已有读数（缓存先出的那次）：失败不清空页面，提示条给原因。
            if (withSkeleton) { setLoadError(msg); setLoading(false) }
            else { setRefreshing(false); setRefreshError(msg) }
          })
      }, [sessionId, finishShow])
      const load = React.useCallback((silent, opts) => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        const force = !!(opts && opts.force)
        // 15 秒内存缓存：切 tab 回来不重跑三个子进程。动作之后的刷新带 force，不作此捷径。
        if (!force && Date.now() - KB_SHOW_MEM.at < KB_SHOW_MEM_TTL
          && KB_SHOW_MEM.sid === sessionId && KB_SHOW_MEM.payload) {
          adopt(KB_SHOW_MEM.payload, !!silent); setLoading(false)
          return
        }
        if (silent) { setRefreshing(true); readFull(id, false, true); return }
        // 重试（force）直接重读，不先出任何缓存：按下重试的人要的是新读数。
        if (force) { readFull(id, true); return }
        // 首次进页：骨架照出，同时问落盘缓存的上次读数时间——它在就先标「刷新中」，
        // 全量读数回来后这条让位。
        host.call('ascend-kb-sync-cached', { sessionId })
          .then((c) => {
            if (id === seqObj.n && c && c.cached === true && c.at) setPreAt(String(c.at))
          })
          .catch(() => { /* 没有缓存或快查失败：骨架照旧，不编「上次读数」 */ })
        readFull(id, true)
      }, [sessionId, adopt, seq, readFull])
      React.useEffect(() => { load() }, [load])
      // 两种加载中：还没有任何读数（读数位用占位条），与已有读数正在重读（读数留着）。
      // 后者只从「重试」和换会话进来。两者都要在提示条上给进行中反馈并锁住动作：
      // 一次重读在宿主起三个 Python 子进程，连点会重复起。
      const pending = loading && !status
      const locked = loading || !!busy
      // 整条读取失败、没有任何读数可看（调用不到端点，或端点报失败）：各槽位统一说「读不到」，
      // 不写「从未核对」「未记录」这类没读到就下的结论。已有读数时重读失败不算：那时读数与
      // 开关仍是上次读到的，来源照那次说。
      const readFailed = status ? status.ok === false : !!loadError

      const sync = status && status.sync ? status.sync : null
      const data = sync && sync.ok === true ? sync.data : null
      const syncState = sync && sync.ok === true ? String(sync.state || 'ok') : ''
      const syncError = sync && sync.ok === true && sync.error ? sync.error : null
      const targetsPart = status && status.targets ? status.targets : null
      const targets = targetsPart && targetsPart.ok === true ? targetsPart.data : null
      const remotes = targets && Array.isArray(targets.remotes) ? targets.remotes : []
      // 三个状态读脚本的真实字段：offline / enabled / same_repo。关闭与离线是两回事，
      // 前者是个人设置，后者是部署声明；同源校验不一致时脚本不自动合并，页面只说这一行。
      const offline = !!(data && data.offline)
      const disabled = !!(data && data.enabled === false)
      const sameRepoMismatch = !!(data && data.same_repo === false)
      const config = data && data.config ? data.config : null
      const cfgSource = readFailed
        ? '这次没读到'
        : offline
          ? '部署声明（offline）'
          : (config ? (config.source === 'default' ? '默认值（未写入 .local/settings.json）' : '个人设置') : '未读到配置')
      // 归属仓：脚本给 identity_* 四项。旧脚本没有这四项时如实说读不到，不拿同步源冒充。
      const identityRemote = data ? String(data.identity_remote || '') : ''
      const identityUrl = data ? String(data.identity_url || '') : ''
      const identityExplicit = !!(data && data.identity_explicit === true)
      const identityResolved = data && data.identity_resolved === false
        ? false
        : (data && data.identity_resolved === true ? true : null)
      const identityRemoteObj = remotes.filter(r => r && r.name === identityRemote)[0] || null
      const identityWhere = identityUrl || (identityRemoteObj
        ? String(identityRemoteObj.url || identityRemoteObj.host || '') : '')
      // 只有**显式配置**的归属仓解析不到才算异常：默认 origin 在本机不存在（单远端检出）时
      // 后端按设计放行合并，identity_resolved 同样是 false，不能误报成「未自动合并」。
      const identityUnresolved = (identityExplicit && identityResolved === false)
        || !!(syncState === 'error' && syncError && syncError.code === 'E_IDENTITY')
      const identityIssue = sameRepoMismatch || identityUnresolved
      const syncRemoteForIdentity = (data && data.remote) || (draft && draft.remote) || ''

      const pluginsSeq = React.useState(() => ({ n: 0 }))[0]
      const loadPlugins = React.useCallback(() => {
        const id = ++pluginsSeq.n
        setPluginsLoading(true)
        return host.call('ascend-plugins-status', { sessionId })
          .then((r) => {
            if (id !== pluginsSeq.n) return null
            setPluginsLoading(false)
            if (!r || r.ok !== true || typeof r.state !== 'string') {
              if (r && r.ok !== true) setPluginsError(String(r.message || r.error || '插件状态端点返回失败'))
              else setPluginsError(null)
              setPlugins(null)
              return null
            }
            setPluginsError(null)
            setPlugins(r)
            return r
          })
          .catch((e) => {
            if (id !== pluginsSeq.n) return null
            setPluginsLoading(false)
            setPluginsError(String((e && e.message) || e))
            return null
          })
      }, [sessionId, pluginsSeq])
      React.useEffect(() => { loadPlugins() }, [loadPlugins])

      function doApplyPlugins() {
        if (pluginsBusy || locked) return
        setPluginsBusy('apply')
        setPluginsFlash(null)
        host.call('ascend-plugins-apply', { sessionId })
          .then((r) => {
            setPluginsBusy('')
            if (!r || r.ok !== true) {
              const why = String((r && (r.message || r.error)) || '插件安装端点返回失败')
              setPluginsFlash({ kind: 'err', text: '安装/更新失败：' + why + '。',
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: 'python3 scripts/install.py --no-update --no-doctor' })
              return
            }
            if (typeof r.state !== 'string') {
              setPluginsFlash({ kind: 'err', text: '插件安装端点返回了不认识的格式。' })
              return
            }
            if (r.status && typeof r.status === 'object') {
              setPlugins(r.status); setPluginsError(null); setPluginsLoading(false)
            } else {
              loadPlugins()
            }
            if (r.state === 'no-node' || r.state === 'no-dsh' || r.state === 'status-failed' || r.state === 'no-channel') {
              setPluginsFlash({ kind: 'warn', text: (r.message || r.reason || '这台机器暂时不能安装 DSH 插件') + '。',
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: r.state === 'no-channel' ? 'python3 scripts/install.py --no-update --no-doctor' : '' })
              return
            }
            if (r.state === 'noop') {
              setPluginsFlash({ kind: 'ok', text: r.message || 'DSH 插件已是最新。' })
              return
            }
            if (r.state === 'partial') {
              setPluginsOpen(true)
              const detail = (Array.isArray(r.actions) ? r.actions : [])
                .filter(a => a && !a.ok && a.output_tail)
                .map(a => String(a.name) + '：' + String(a.output_tail).split('\n').slice(-3).join(' / '))
                .join('\n')
              setPluginsFlash({ kind: 'err', text: (r.message || '部分插件没装成功') + '。', detail: detail,
                hint: '也可以在终端执行 python3 scripts/install.py --no-update --no-doctor',
                cmd: 'python3 scripts/install.py --no-update --no-doctor' })
              return
            }
            const restart = r.restart && typeof r.restart === 'object' ? r.restart : {}
            const need = Array.isArray(restart.need_restart) ? restart.need_restart : []
            const msg = restart.message
              ? ((r.message ? String(r.message) + ' ' : '') + String(restart.message))
              : String(r.message || '插件已更新。')
            const deferredCount = Array.isArray(r.deferred) ? r.deferred.length : 0
            setPluginsFlash({ kind: (need.length || deferredCount) ? 'warn' : 'ok', text: msg })
          })
          .catch((e) => {
            setPluginsBusy('')
            setPluginsFlash({ kind: 'err', text: '安装/更新失败：调用不到插件端点。',
              detail: String((e && e.message) || e) })
          })
      }

      function doMerge() {
        if (busy) return
        setBusy('merge')
        setFlash(null)
        host.call('ascend-kb-sync-merge', { sessionId })
          .then((r) => {
            setBusy('')
            const baseFlash = kbMergeFlash(r)
            setFlash(baseFlash)
            load(true, { force: true })
            loadPlugins().then((pluginStatus) => {
              const pending = pluginStatus && pluginStatus.state === 'ok'
                ? Number(pluginStatus.pending_count || 0) : 0
              if (pending > 0 && r && r.ok === true && r.merged === true) {
                setFlash(Object.assign({}, baseFlash, {
                  text: String(baseFlash.text || '') + '有 ' + pending + ' 个 DSH 插件待更新，见下方插件块。',
                }))
              }
            })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '同步失败：调用不到同步端点。', detail: String((e && e.message) || e) })
          })
      }
      function doSave() {
        if (busy || !draft) return
        setBusy('save')
        setFlash(null)
        host.call('ascend-kb-sync-save', {
          sessionId: sessionId,
          remote: draft.remote,
          branch: draft.branch,
          autoCheck: !!draft.autoCheck,
          autoMerge: !!draft.autoMerge,
          checkEnabled: !!draft.checkEnabled,
          checkFullAccess: !!draft.checkFullAccess,
          checkMinutes: kbCheckMinutesOf(draft.checkMinutes),
          expectSha256: status && status.settings_sha256 ? String(status.settings_sha256) : '',
        })
          .then((r) => {
            setBusy('')
            if (!r || r.ok !== true) {
              setFlash({ kind: 'err', text: '保存失败：' + kbReasonOf(r) + '。', hint: kbHintFor(r && r.code),
                detail: r && r.detail ? String(r.detail) : '' })
              return
            }
            setFlash({ kind: 'ok', text: '已保存到 ' + KB_SETTINGS_PATH + '。修改下次开单生效。' })
            setDirty(false)
            load(true, { force: true })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '保存失败：调用不到保存端点。', detail: String((e && e.message) || e) })
          })
      }
      // 写归属仓：页脚「修改」与两条不一致提示共用的动作，走 `ascend-kb-sync-identity`。
      function doIdentity(target) {
        const name = String(target || '').trim()
        if (busy) return
        if (!name) {
          setFlash({ kind: 'err', text: '没有选远端，无法设为归属仓。' })
          return
        }
        setBusy('identity')
        setFlash(null)
        host.call('ascend-kb-sync-identity', {
          sessionId: sessionId,
          remote: name,
          expectSha256: status && status.settings_sha256 ? String(status.settings_sha256) : '',
        })
          .then((r) => {
            setBusy('')
            if (!r || r.ok !== true) {
              setFlash({ kind: 'err', text: '没能设为归属仓：' + kbReasonOf(r) + '。',
                hint: kbHintFor(r && r.code),
                // 参数错误的原文是中文说明（如「远端不存在」），比脚本输出信封更好读；其余保留原文。
                detail: r && r.detail
                  ? (r.code === 'E_ARGS' && r.message ? String(r.message) : String(r.detail))
                  : '' })
              return
            }
            setIdentityEdit(false)
            setFlash({ kind: 'ok', text: '已把 ' + name + ' 设为归属仓。' })
            load(true, { force: true })
          })
          .catch((e) => {
            setBusy('')
            setFlash({ kind: 'err', text: '没能设为归属仓：调用不到设置端点。',
              detail: String((e && e.message) || e) })
          })
      }
      // 同源分歧只出一条提示：原因 + 一句下一步 + 按钮。「改回 origin」是解析不到时的出口。
      function identityPrompt(kind) {
        const reset = kind === 'reset'
        const target = reset ? 'origin' : syncRemoteForIdentity
        return {
          kind: 'warn',
          code: reset ? 'E_IDENTITY' : 'E_SAME_REPO',
          text: reset ? '归属仓解析不到，未自动合并。' : '同步源与归属仓不同源，未自动合并。',
          hint: reset ? '改回 origin（默认），或把该远端补回来。'
            : '把同步源设为归属仓，或把同步源换到与归属仓同源的远端。',
          action: target ? React.createElement('button', {
            type: 'button', style: KB_BTN, disabled: locked, onClick: () => doIdentity(target),
          }, busy === 'identity' ? '设置中' : (reset ? '改回 origin' : '把 ' + target + ' 设为归属仓')) : null,
        }
      }
      function setRemote(name) {
        const picked = remotes.filter(r => r && r.name === name)[0]
        setDraft(Object.assign({}, draft, { remote: name, branch: (picked && picked.base) || (draft && draft.branch) || '' }))
        setDirty(true)
      }
      function setBranch(name) {
        setDraft(Object.assign({}, draft, { branch: name }))
        setDirty(true)
      }
      function setSwitch(key, value) {
        setDraft(Object.assign({}, draft, { [key]: value }))
        setDirty(true)
      }
      function setCheckMinutes(value) {
        setDraft(Object.assign({}, draft, { checkMinutes: kbCheckMinutesOf(value) }))
        setDirty(true)
      }

      const syncAction = (kind) => React.createElement('button', {
        type: 'button',
        style: kind === 'primary' ? KB_BTN_PRIMARY : KB_BTN,
        disabled: locked,
        onClick: doMerge,
      }, busy === 'merge'
        ? [React.createElement('span', { key: 'spin', className: 'sleu-kb-spin', 'aria-hidden': 'true' }), '同步中']
        : '立即同步')

      // 「重试」与「立即同步」同一做法：动作进行中不消失，置灰不可点。
      // 「重试」要点名重读：带 force 绕过 15 秒记忆缓存，也不先出落盘缓存——
      // 按下重试的人要的是新读数，先给旧读数再报失败等于没重试。
      const retryAction = () => React.createElement('button', {
        type: 'button', style: KB_BTN, disabled: locked, onClick: () => load(null, { force: true }),
      }, '重试')

      // 一块状态区（四个状态共用）：提示条只换样式与文案，动作位放「立即同步」。
      // 动作位单独算：同步可做时任何一条提示都带着它，做完一次动作不必先关掉提示才能再做。
      let banner = null
      if (loading) {
        // 提示条加载中就说加载中：读数回来后同一条位置换成真实状态，读者不必重新找。
        // 重读时也走这一条：「重试」按钮随提示条一起让位，连点不到。
        banner = { kind: 'muted', pending: true, text: '正在读取本机状态' }
      } else if (flash) {
        // 同源分歧只出一条：结果提示若是这类原因，直接换成带按钮的那条，不再另起一行。
        banner = flash.code === 'E_SAME_REPO' ? identityPrompt('same')
          : (flash.code === 'E_IDENTITY' ? identityPrompt('reset') : Object.assign({}, flash))
      } else if (status && status.ok === false) {
        banner = { kind: 'err', text: '读取失败：' + kbReasonOf(status) + '。',
          hint: kbHintFor(status.code), detail: status.detail ? String(status.detail) : '' }
      } else if (!sync) {
        banner = null
      } else if (sync.ok !== true) {
        banner = { kind: 'err', text: '读不到同步状态：' + kbReasonOf(sync) + '。',
          hint: kbHintFor(sync.code), detail: sync.detail ? String(sync.detail) : '' }
      } else if (syncState === 'offline' || offline) {
        banner = { kind: 'muted', text: '离线部署（' + (data.offline_source || 'deployment.yaml') + '）：不检查更新，也不合并。诊断照常。' }
      } else if (syncState === 'disabled' || disabled) {
        // 「自动检查更新」只管开单自动拉取 / 自动合并；后台提醒检查与手动同步不受它影响。
        banner = { kind: 'muted', text: '已关闭（个人设置）：开单时不自动拉取，也不自动合并。',
          hint: '后台提醒检查与「立即同步」不受这个开关影响。' }
      } else if (syncState === 'error') {
        const errCode = syncError && syncError.code
        banner = errCode === 'E_SAME_REPO' ? identityPrompt('same')
          : (errCode === 'E_IDENTITY' ? identityPrompt('reset')
            : { kind: 'err', text: '同步失败：' + kbReasonOf(syncError) + '。',
              hint: kbHintFor(syncError && syncError.code) })
      } else if (sameRepoMismatch) {
        banner = identityPrompt('same')
      } else if (identityUnresolved) {
        // 显式配置的归属仓解析不到：打开本页就该看到可操作的出口，不能只等点同步后才报。
        banner = identityPrompt('reset')
      } else if (syncState === 'no-remote') {
        banner = remotes.length
          ? { kind: 'muted', text: '还没有配置同步源。选一个远端后点「保存」。' }
          : { kind: 'warn', text: '本机没有配置远端。同步源无处可选。',
            hint: '添加远端后刷新本页。', cmd: 'git remote add origin <地址>' }
      } else if (syncState === 'unfetched') {
        banner = { kind: 'muted', text: '远端分支还没拉取过（' + (data.remote || '?') + '/' + (data.branch || '?') + '）。',
          hint: '点「立即同步」拉一次远端，再按配置合并。' }
      } else if (data.last_failure) {
        // 上一次 fetch 失败过（脚本从状态文件读出）：重新打开本页也显示原因与 git 原始输出。
        // 失败的来源也可能是后台提醒检查（kb_sync 记 `last_source: check`）：那不是用户的
        // 同步失败，标题要分开说。提醒检查关掉后这条不再用失败横幅催人，只留一句说明。
        const fromCheck = data.last_source === 'check'
        const checkOff = fromCheck && draft && draft.checkEnabled === false
        if (checkOff) {
          banner = { kind: 'muted',
            text: '提醒检查已关闭，上次后台检查失败：' + kbReasonOf(data.last_failure) + '。',
            detail: data.last_error ? String(data.last_error) : '' }
        } else {
          // 凭据类失败的下一步取决于开关：没开完全权限就先指到开关；开了还失败说明凭据本身
          // 有问题，指到终端复核。
          const credentialHint = fromCheck && data.last_failure.code === 'E_CREDENTIAL'
            ? (draft && draft.checkFullAccess === false
              ? '后台检查没开完全权限，受限档位里拿不到凭据；可在下方打开「后台检查用完全权限」，或去终端跑 python3 scripts/kb_sync.py --merge --force。'
              : '当前设置已用完全权限；上次失败可能发生在打开开关之前，先去终端跑 python3 scripts/kb_sync.py --merge --force 复核 git 凭据。')
            : (fromCheck ? (kbHintFor(data.last_failure.code) || '点「立即同步」重试。') : '点「立即同步」重试。')
          banner = { kind: 'warn',
            text: (fromCheck ? '上次后台检查失败：' : '上次同步失败：') + kbReasonOf(data.last_failure) + '。',
            hint: credentialHint,
            detail: data.last_error ? String(data.last_error) : '' }
        }
      } else if (!targetsPart || targetsPart.ok !== true) {
        banner = { kind: 'err', text: '读不到远端列表：' + kbReasonOf(targets || {}) + '。',
          hint: kbHintFor(targetsPart && targetsPart.code), detail: targetsPart && targetsPart.detail ? String(targetsPart.detail) : '' }
      } else if (!remotes.length) {
        banner = { kind: 'warn', text: '本机没有配置远端。同步源无处可选。',
          hint: '添加远端后刷新本页。', cmd: 'git remote add origin <地址>' }
      } else if (!data.last_checked) {
        banner = { kind: 'muted', text: '还没有核对过远端。',
          hint: '点「立即同步」拉一次远端，再按配置合并。' }
      } else if (data.behind === null) {
        banner = { kind: 'muted', text: '读不到落后的提交数（git rev-list 没有给出数字）。',
          hint: '稍后再点「立即同步」重试。' }
      } else if (typeof data.behind === 'number' && data.behind > 0) {
        // 改动面的计数来自 kb_sync 的 --show：只列这次真会带进来的目录，不写死一份目录名。
        // 面板代码在 dsh-plugins/ 下，它更新时旧面板要重启才换，所以在合并前就把这一步说清楚。
        const KB_SURFACE_DIRS = [
          ['knowledge', 'knowledge/'], ['routing', 'triage-tree.d/'], ['reference', 'references/'],
          ['methodology', 'skills/'], ['panel', 'dsh-plugins/'], ['other', '其他文件'],
        ]
        const surface = data.surface && typeof data.surface === 'object' ? data.surface : null
        const incoming = surface
          ? KB_SURFACE_DIRS
            .filter((item) => Number(surface[item[0]]) > 0)
            .map((item) => item[1] + ' ' + Number(surface[item[0]]))
          : []
        const knowledgeish = surface
          ? ['knowledge', 'routing', 'reference', 'methodology']
            .some((key) => Number(surface[key]) > 0)
          : true
        const panelIncoming = !!(surface && Number(surface.panel) > 0)
        // 合并前同名文件：本地已有、上游这次会带上的未跟踪文件。proposals/signals/ 下的
        // 点同步时归档，其余会挡住合并；提前说清，用户不用点一次才知道。
        const archiveSoon = Array.isArray(data.collisions_archive) ? data.collisions_archive : []
        const blockNow = Array.isArray(data.collisions_block) ? data.collisions_block : []
        let collisionNote = ''
        if (Number(data.ahead) === 0) {
          if (data.collisions_truncated) {
            collisionNote = ' 未跟踪同名文件超过上限，本次不会自动合并。'
          } else {
            if (archiveSoon.length) {
              collisionNote += ' 这次同步会先把 ' + archiveSoon.length
                + ' 个本地未入库信号归档到 .local/kb-sync-archive/<时间戳>/，再合并。'
            }
            if (blockNow.length) {
              collisionNote += ' 本地还有 ' + blockNow.length + ' 个未跟踪的同名文件或目录会挡住合并：'
                + blockNow.slice(0, 3).join('、') + (blockNow.length > 3 ? ' 等' : '') + '。'
            }
          }
        }
        banner = {
          kind: 'warn',
          text: '落后 ' + data.behind + ' 个提交。'
            + (incoming.length
              ? '本次合并会带进：' + incoming.join('、') + '。'
              : '本次合并会把 knowledge/、references/ 与 skills/ 一起更新。')
            + (knowledgeish ? '知识立即生效，流程文件下次会话生效。' : '')
            + (panelIncoming ? '面板代码也会更新：刷新页面加载界面改动，宿主半有改动需重启 DSH；从插件页装的要先重装。' : '')
            + collisionNote,
        }
      } else {
        banner = { kind: 'ok', text: '本机与远端一致。' }
      }
      // 手动同步走 `--merge --force`，不受「自动检查更新」（sync.enabled）拦：关着也给按钮。
      const canSync = !offline && remotes.length > 0 && sync && sync.ok === true
      // 同步进行中也保留这颗按钮（文案变「同步中」+ spinner，禁用），页面不换骨架屏。
      // 加载中那条提示条不带动作：读数还没核对完，「立即同步」与「重试」都不该出现在它旁边。
      if (banner && !banner.action && !loading && canSync) {
        banner.action = syncAction('quiet')
      } else if (banner && !banner.action && banner.kind === 'err' && !loadError) {
        // 这次读取已经失败时「重试」在上面那条，这里不再重复一颗。
        banner.action = retryAction()
      }
      // 读取本身失败（调用不到端点）与读到的状态是两件事，分两条提示条说：这次失败单独一条
      // 放在最上面，状态照上次读到的分段结果说，不让这次的失败顶掉分段原因与原文。
      let readFailure = null
      if (loadError && !loading) {
        readFailure = status
          ? { kind: 'err', text: '重读失败：' + loadError + '。', hint: '下面仍是上次读到的状态。' }
          : { kind: 'err', text: '读取失败：' + loadError + '。', hint: '检查本页所在目录是不是仓库根，再刷新本页。' }
        readFailure.action = retryAction()
      }
      // 缓存与重读的反馈，独立于上面的状态提示条：首屏加载中若落盘缓存说有过上次读数，
      // 标「刷新中」；缓存先出后的重读同理；失败说原因。失败态只在手上已有读数时出现
      // （首次进页的失败走 readFailure）。
      let refreshStrip = null
      if (loading && preAt) {
        refreshStrip = { kind: 'muted', pending: true,
          text: '上次同步读数（' + kbStamp(preAt) + '）· 刷新中' }
      } else if (!loading && (refreshing || refreshError)) {
        refreshStrip = refreshing
          ? { kind: 'muted', pending: true, text: '上次读数' + (staleAt ? '（' + kbStamp(staleAt) + '）' : '') + ' · 刷新中' }
          : { kind: 'warn', text: '刷新失败：' + refreshError + '。',
            hint: staleAt ? '下面仍是上次读数（' + kbStamp(staleAt) + '）。' : '' }
        if (refreshStrip && !refreshing) refreshStrip.action = retryAction()
      }
      const refreshNode = refreshStrip ? KbBanner(Object.assign({ key: 'refresh-strip' }, refreshStrip)) : null
      const bannerNode = readFailure
        ? [KbBanner(Object.assign({ key: 'read-failure' }, readFailure)),
          banner ? KbBanner(Object.assign({ key: 'status' }, banner)) : null]
        : (banner ? KbBanner(banner) : null)
      const statusNode = bannerNode
        ? (Array.isArray(bannerNode) ? [refreshNode].concat(bannerNode) : [refreshNode, bannerNode])
        : refreshNode

      const remoteValue = draft ? draft.remote : ''
      const remoteOptions = pending
        ? [React.createElement('option', { key: 'r-pending', value: '' }, '读取中')]
        : remotes.map(r => React.createElement('option', { key: 'r-' + r.name, value: r.name },
          r.name + (r.host ? ' · ' + r.host : '') + (r.last_used ? ' · 上次使用 ' + kbStamp(r.last_used) : '')))
      if (!pending && remoteValue && !remotes.some(r => r && r.name === remoteValue)) {
        remoteOptions.unshift(React.createElement('option', { key: 'r-stale', value: remoteValue },
          remoteValue + ' · 本机没有这个远端'))
      }
      const selected = remotes.filter(r => r && r.name === remoteValue)[0] || null
      const branches = []
      if (selected && selected.base) branches.push(selected.base)
      if (draft && draft.branch) branches.push(draft.branch)
      if (targets && targets.target && targets.target.base) branches.push(targets.target.base)
      const branchList = branches.filter((b, i) => b && branches.indexOf(b) === i)
      const lastUsed = selected && selected.last_used ? kbStamp(selected.last_used) : ''
      const canSave = !offline && remotes.length > 0 && !!draft && !!draft.remote && !locked

      const sourceCard = React.createElement('div', { className: 'sleu-kb-card' },
        React.createElement('div', { className: 'sleu-kb-card-head' },
          React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-card-t' }, '同步源'),
            React.createElement('div', { className: 'sleu-kb-card-sub' }, '这个远端会 merge 进本机检出。列事实，不预设用途。')),
          React.createElement('button', {
            type: 'button',
            style: Object.assign({}, KB_BTN, (!canSave || !dirty) ? { opacity: 0.55, cursor: 'not-allowed' } : {}),
            disabled: !canSave || !dirty,
            onClick: doSave,
          }, busy === 'save' ? '保存中' : '保存')),
        remotes.length === 0 && !pending
          ? React.createElement('div', { className: 'sleu-kb-empty' },
            readFailed
              ? '这次没读到本机状态。按提示条里的原因处理后，点「重试」。'
              : offline
                ? '离线部署：不读同步源。'
                : (!targetsPart || targetsPart.ok !== true)
                  ? '读不到远端列表。先修好 scripts/pr_status.py 的调用，再刷新本页。'
                  : '本机没有配置远端。先在仓库根目录执行 git remote add <名字> <地址>，再刷新本页。')
          : React.createElement('div', { className: 'sleu-kb-row' },
            React.createElement('div', { className: 'sleu-kb-field' },
              React.createElement('label', { htmlFor: 'sleu-kb-remote' }, '远端'),
              React.createElement('select', {
                id: 'sleu-kb-remote',
                className: 'sleu-kb-select',
                'aria-label': '同步源远端',
                value: remoteValue,
                disabled: offline || locked,
                onChange: (e) => setRemote(e.target.value),
              }, remoteOptions)),
            React.createElement('div', { className: 'sleu-kb-field' },
              React.createElement('label', { htmlFor: 'sleu-kb-branch' }, '分支'),
              React.createElement('select', {
                id: 'sleu-kb-branch',
                className: 'sleu-kb-select',
                'aria-label': '同步源分支',
                value: draft ? draft.branch : '',
                disabled: offline || locked || branchList.length === 0,
                onChange: (e) => setBranch(e.target.value),
              }, pending
                ? React.createElement('option', { key: 'b-pending', value: '' }, '读取中')
                : (branchList.length
                  ? branchList.map(b => React.createElement('option', { key: 'b-' + b, value: b }, b))
                  : React.createElement('option', { value: '' }, '远端没给分支')))),
            lastUsed ? React.createElement('div', { className: 'sleu-kb-hint' }, '上次使用：' + lastUsed) : null),
        dirty ? React.createElement('div', { className: 'sleu-kb-dirty' },
          '有未保存的改动。点「保存」写进 ' + KB_SETTINGS_PATH + '。') : null,
      )

      // 「来源：」这一行加载中是占位条：有读数前不写「未读到配置」，那会被读成读失败。
      const sourceLine = () => React.createElement('div', { className: 'sleu-kb-switch-src' },
        pending ? '来源：' : '来源：' + cfgSource,
        pending ? React.createElement(KbBar, { width: 96, height: 10 }) : null)

      const switchRow = (title, desc, key) => React.createElement('div', { className: 'sleu-kb-switch-row', key: key },
        React.createElement('div', { className: 'sleu-kb-switch-main' },
          React.createElement('div', { className: 'sleu-kb-switch-t' }, title),
          React.createElement('div', { className: 'sleu-kb-switch-d' }, desc),
          sourceLine()),
        React.createElement(KbSwitch, {
          label: title,
          checked: !!(draft && draft[key]),
          disabled: offline || !draft || locked,
          onChange: (v) => setSwitch(key, v),
        }))

      const checkChoices = KB_CHECK_MINUTES.slice()
      if (draft && checkChoices.indexOf(draft.checkMinutes) < 0) checkChoices.push(draft.checkMinutes)
      const switches = React.createElement('div', { className: 'sleu-kb-card' },
        switchRow('自动检查更新', '诊断开单时 fetch 一次，并按配置自动合并。关闭后开单不自动拉取、不自动合并；不影响「提醒检查」与「立即同步」。', 'autoCheck'),
        switchRow('自动合并', '仅当工作区干净、当前在配置分支上、且可快进时合并。不满足只提示，不 rebase。', 'autoMerge'),
        switchRow('提醒检查', '后台定期检查知识库是否落后，落后时在诊断状态条提示。关闭后后台不再检查、不再提示；不影响开单自动拉取与「立即同步」。', 'checkEnabled'),
        switchRow('后台检查用完全权限', '后台提醒检查默认以完全权限跑 scripts/kb_sync.py --check（只 fetch、不改检出），不经过 DSH 沙箱。关闭后按 DSH 部署默认的权限模式跑；受限权限模式可能拿不到 git 凭据。只影响这一条检查。', 'checkFullAccess'),
        React.createElement('div', { className: 'sleu-kb-switch-row', key: 'checkMinutes' },
          React.createElement('div', { className: 'sleu-kb-switch-main' },
            React.createElement('div', { className: 'sleu-kb-switch-t' }, '检查间隔'),
            React.createElement('div', { className: 'sleu-kb-switch-d' }, '「提醒检查」打开时按这个间隔检查一次。'),
            sourceLine()),
          React.createElement('select', {
            className: 'sleu-kb-select',
            'aria-label': '检查间隔',
            value: draft ? String(draft.checkMinutes) : '30',
            disabled: offline || !draft || locked || !(draft && draft.checkEnabled),
            onChange: (e) => setCheckMinutes(e.target.value),
          }, checkChoices.map(n => React.createElement('option', { key: 'm-' + n, value: String(n) }, n + ' 分钟')))),
      )

      const pluginsOk = !!(plugins && plugins.state === 'ok')
      const pluginPendingCount = pluginsOk ? Number(plugins.pending_count || 0) : 0
      const pluginCanApply = pluginsOk && plugins.can_apply === true && !locked && !pluginsBusy && !pluginsLoading
      let pluginsSummary = ''
      if (pluginsLoading) pluginsSummary = '正在检查插件状态…'
      else if (pluginsError) pluginsSummary = '插件状态查询失败：' + pluginsError
      else if (!plugins) pluginsSummary = '插件状态尚未检查'
      else if (plugins.state === 'no-node') pluginsSummary = '无法检查：' + (plugins.reason || '本机没有 Node')
      else if (plugins.state === 'no-dsh') pluginsSummary = '无法检查：' + (plugins.reason || '找不到 DSH profile')
      else if (plugins.state === 'status-failed') pluginsSummary = '无法检查：' + (plugins.reason || '现状快检失败')
      else if (plugins.state === 'ok') pluginsSummary = plugins.summary || '已检查'
      else pluginsSummary = plugins.reason || '插件状态未就绪'
      const pluginsCard = React.createElement('div', { className: 'sleu-kb-plugins', 'aria-label': 'DSH 插件' },
        React.createElement('div', { className: 'sleu-kb-plugins-head' },
          React.createElement('div', { className: 'sleu-kb-plugins-t' }, 'DSH 插件'),
          React.createElement('div', { className: 'sleu-kb-plugins-sum' }, pluginsSummary)),
        React.createElement('div', { className: 'sleu-kb-plugins-row' },
          pluginsOk && pluginPendingCount > 0 && pluginCanApply
            ? React.createElement('button', { type: 'button', style: KB_BTN_PRIMARY,
                disabled: !pluginCanApply, onClick: doApplyPlugins },
              pluginsBusy === 'apply' ? '安装中' : '安装/更新 DSH 插件')
            : React.createElement('button', { type: 'button', style: KB_BTN,
                disabled: locked || pluginsLoading || !!pluginsBusy,
                onClick: () => { setPluginsFlash(null); loadPlugins() } },
              pluginsBusy === 'apply' ? '处理中' : (pluginsLoading ? '检查中' : '重新检查')),
          pluginsOk && Array.isArray(plugins.packages) && plugins.packages.length
            ? React.createElement('button', { type: 'button', className: 'sleu-kb-plugins-fold',
                'aria-expanded': pluginsOpen ? 'true' : 'false', onClick: () => setPluginsOpen(!pluginsOpen) },
              (pluginsOpen ? '▾ ' : '▸ ') + '七个包明细')
            : null),
        pluginsOk && pluginPendingCount > 0 && !plugins.can_apply
          ? React.createElement('div', { className: 'sleu-kb-plugins-msg is-warn' },
            (plugins.apply_block_reason ? plugins.apply_block_reason + '；' : '')
            + '当前不能直接安装：在终端执行 python3 scripts/install.py --no-update --no-doctor，或在 DSH 会话里调用 /preload-panel。')
          : null,
        pluginsOk && pluginsOpen && Array.isArray(plugins.packages)
          ? React.createElement('ul', { className: 'sleu-kb-plugins-list' },
            plugins.packages.map(p => React.createElement('li', { key: 'pkg-' + p.name }, p.text || p.name)))
          : null,
        pluginsOk && plugins.restart_pending && plugins.restart_pending.active
          ? React.createElement('div', { className: 'sleu-kb-plugins-pending' },
            plugins.restart_pending.message || '已安装或更新插件，需完全退出并重开 DSH Desktop 生效。')
          : null,
        pluginsFlash
          ? React.createElement('div', { className: 'sleu-kb-plugins-msg is-' + (pluginsFlash.kind === 'err' ? 'err' : (pluginsFlash.kind === 'warn' ? 'warn' : 'ok')) },
            pluginsFlash.text,
            pluginsFlash.hint ? React.createElement('div', null, pluginsFlash.hint) : null,
            pluginsFlash.cmd ? React.createElement('code', { className: 'sleu-kb-cmd' }, pluginsFlash.cmd) : null,
            pluginsFlash.detail ? React.createElement('div', null, pluginsFlash.detail) : null)
          : null)

      // 页脚常驻的归属仓一行：读事实；「修改」在同排展开远端下拉，写入走新端点。
      // 与同步源不一致时这行用警示色，但不再复制一条带按钮的提示（同源分歧的提示只留一条）。
      let identityText = readFailed ? '归属仓：读不到（这次读取失败）' : '归属仓：读不到'
      if (data) {
        if (identityRemote) {
          identityText = '归属仓：' + identityRemote + '（' + (identityWhere || '地址未知') + '）'
            + (identityExplicit ? '' : ' · 默认')
        } else {
          identityText = '归属仓：读不到（同步脚本还没给这一项）'
        }
        if (identityUnresolved) identityText += ' · 解析不到'
        else if (sameRepoMismatch) identityText += ' · 与同步源不同源'
      }
      const identityOptions = remotes.map(r => React.createElement('option',
        { key: 'ident-' + r.name, value: r.name }, r.name + (r.host ? ' · ' + r.host : '')))
      const identityRow = React.createElement('div', {
        className: 'sleu-kb-idrow' + (identityIssue ? ' is-warn' : ''),
      },
        React.createElement('span', { className: 'sleu-kb-id' },
          pending ? '归属仓：' : identityText,
          pending ? React.createElement(KbBar, { width: 180, height: 11 }) : null),
        data ? React.createElement('button', {
          type: 'button', style: KB_BTN, disabled: locked,
          onClick: () => {
            if (identityEdit) { setIdentityEdit(false); return }
            setIdentityPick(identityRemote || (remotes[0] && remotes[0].name) || '')
            setIdentityEdit(true)
          },
        }, identityEdit ? '收起' : '修改') : null,
        identityEdit && remotes.length
          ? React.createElement('select', {
            className: 'sleu-kb-select',
            'aria-label': '归属仓远端',
            value: identityPick,
            disabled: locked,
            onChange: (e) => setIdentityPick(e.target.value),
          }, identityOptions)
          : null,
        identityEdit && remotes.length
          ? React.createElement('button', {
            type: 'button', style: KB_BTN, disabled: locked || !identityPick,
            onClick: () => doIdentity(identityPick),
          }, busy === 'identity' ? '设置中' : '设为归属仓')
          : null,
        identityEdit && !remotes.length
          ? React.createElement('span', { className: 'sleu-kb-hint' }, '没有可选的远端。')
          : null,
      )

      const behindKnown = data && typeof data.behind === 'number'
      const behindTone = !behindKnown ? 'muted' : (data.behind > 0 ? 'warn' : 'ok')
      const behindNote = data && typeof data.skipped === 'number' && data.skipped > 0
        ? '另有 ' + data.skipped + ' 个提交跳过'
        : ''
      // 同步状态这一段没读到时，四个读数统一说「读不到」：「未记录」「从未核对」是读到之后的结论。
      const unread = !data
      const localRev = data && data.local_rev ? data.local_rev : ''
      const remoteRev = data && data.remote_rev ? data.remote_rev : ''
      const lastChecked = data && data.last_checked ? data.last_checked : ''

      return React.createElement('div', {
        className: 'sleu-kb' + (pending ? '' : ' is-ready'),
        'aria-busy': locked ? 'true' : 'false',
      },
        React.createElement('div', { className: 'sleu-kb-grid' },
          React.createElement(KbStat, { key: 'local', label: '本机版本',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (localRev ? 'v' + kbShortRev(localRev) : '未记录')),
            tone: pending ? '' : (unread || !localRev ? 'muted' : '') }),
          React.createElement(KbStat, { key: 'remote', label: '远端版本',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (remoteRev ? 'v' + kbShortRev(remoteRev) : (offline ? '不检查' : '未核对'))),
            tone: pending ? '' : (unread || !remoteRev ? 'muted' : '') }),
          React.createElement(KbStat, { key: 'behind', label: '落后',
            value: pending ? React.createElement(KbBar, { width: 44, height: 18 })
              : (unread ? '读不到' : (behindKnown ? String(data.behind) : (lastChecked ? '读不出' : '未核对'))),
            unit: !pending && behindKnown ? '个提交' : '',
            tone: pending ? '' : behindTone,
            note: pending ? '' : behindNote }),
          React.createElement(KbStat, { key: 'checked', label: '上次核对',
            value: pending ? React.createElement(KbBar, { width: 76, height: 18 })
              : (unread ? '读不到' : (lastChecked ? kbAgo(lastChecked) : '从未核对')),
            tone: pending ? '' : (unread || !lastChecked ? 'muted' : '') })),
        statusNode,
        sourceCard,
        switches,
        pluginsCard,
        identityRow,
        React.createElement('div', { className: 'sleu-kb-foot' },
          React.createElement('span', null, '配置'),
          React.createElement('code', { className: 'sleu-kb-code' }, KB_SETTINGS_PATH),
          React.createElement('span', null, '·'),
          React.createElement('span', null, '修改下次开单生效'),
          React.createElement('span', { style: { marginLeft: 'auto' } }, '打开本页不联网；「立即同步」才请求')),
      )
    }

    // 视图由本页自己登记：整页是唯一持有它的地方，不像指标/自演进那样由面板登记。
    // ── 知识库条目视图：浏览整库 case（含无 trace 的外部导入条目）────────────
    //
    // 诊断列表只读 traces/，groom / issue-ingest 导入的 case（无 source_session）在面板
    // 任何地方都看不到。这一段读读侧视图 knowledge/_index/*.list，把整库列出来。
    function kbCopyText(text) {
      function fallbackCopy() {
        if (typeof document === 'undefined') return false
        try {
          const ta = document.createElement('textarea')
          ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0'
          document.body.appendChild(ta); ta.select()
          const ok = document.execCommand('copy')
          document.body.removeChild(ta)
          return ok
        } catch (e) { return false }
      }
      if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(text).then(() => true).catch(() => fallbackCopy())
      }
      return Promise.resolve(fallbackCopy())
    }

    function KbCatBadge(props) {
      const cat = String(props.category || '')
      if (!cat) return null
      return React.createElement('span', { className: 'sleu-kb-badge is-' + cat },
        React.createElement('i', { 'aria-hidden': 'true' }), cat)
    }

    function KbSourceBadge(props) {
      // 来源徽标：source_session 有值 → 「诊断沉淀」（绿）；缺省 → 「外部导入」（琥珀）。
      return String(props.sourceSession || '')
        ? React.createElement('span', { className: 'sleu-kb-badge is-source-diag' }, '诊断沉淀')
        : React.createElement('span', { className: 'sleu-kb-badge is-source-import' }, '外部导入')
    }

    function KbEntryRow(props) {
      const e = props.entry
      const last = e.score !== null && e.score !== undefined || (props.dateKey === 'date' && e.date)
      // 信息层级：细分（框架/域）是最重要的归属 → 实底主徽标与 id 同行；性质 / 来源 /
      // 行动信号 / 验证 / 兼容版本为次级徽标行。severity 是行动信号：数据风险红、
      // 需重启琥珀，benign 不占位。
      const sev = e.severity === 'data-loss-risk' ? '数据风险'
        : (e.severity === 'service-affecting' ? '需重启' : '')
      return React.createElement('div', {
        className: 'sleu-kb-item', role: 'button', tabIndex: 0,
        onClick: props.onOpen,
        onKeyDown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); props.onOpen() } },
      },
        React.createElement('div', { className: 'sleu-kb-item-head' },
          e.ns ? React.createElement('span', { className: 'sleu-kb-badge is-sub' }, e.ns) : null,
          React.createElement('span', { className: 'sleu-kb-item-id' }, e.id),
          React.createElement('span', { className: 'sleu-kb-item-score' },
            props.dateKey === 'date' && e.date ? e.date
              : (e.score !== null && e.score !== undefined ? Number(e.score).toFixed(2) : ''))),
        e.title ? React.createElement('div', { className: 'sleu-kb-item-title' }, e.title) : null,
        React.createElement('div', { className: 'sleu-kb-badges' },
          e.domain === 'hardware'
            ? (e.category ? React.createElement('span', { className: 'sleu-kb-badge' }, e.category) : null)
            : React.createElement(KbCatBadge, { category: e.category }),
          React.createElement(KbSourceBadge, { sourceSession: e.source_session }),
          sev ? React.createElement('span', { className: 'sleu-kb-badge is-sev-' + e.severity }, sev) : null,
          e.verification ? React.createElement('span', { className: 'sleu-kb-badge' }, e.verification) : null,
          e.compat ? React.createElement('span', { className: 'sleu-kb-badge is-compat' }, e.compat) : null),
      )
    }

    function KbEntriesView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null

      const [data, setData] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [error, setError] = React.useState(null)
      const [page, setPage] = React.useState(1)
      // 筛选三段：域（全部/软件/硬件）→ 细分（随域变化：框架或硬件域）→ 性质（只对软件侧）。
      const [domain, setDomain] = React.useState('')
      const [sub, setSub] = React.useState('')
      const [cat, setCat] = React.useState('')
      const [searchInput, setSearchInput] = React.useState('')
      const [searchQ, setSearchQ] = React.useState('')
      const [sort, setSort] = React.useState('score')
      const [dir, setDir] = React.useState('desc')
      // 搜索去抖 250ms：host 端过滤，前端只管节流按键。
      React.useEffect(() => {
        const t = setTimeout(() => { setSearchQ(String(searchInput || '').trim()); setPage(1) }, 250)
        return () => clearTimeout(t)
      }, [searchInput])
      const [seq] = React.useState(() => ({ n: 0 }))
      const load = React.useCallback(() => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        host.call('ascend-kb-entries-list', { sessionId: sessionId, page: page, search: searchQ, domain: domain, sub: sub, category: cat, sort: sort, order: dir })
          .then((payload) => {
            if (id !== seqObj.n) return
            setData(payload); setLoading(false); setError(null)
          })
          .catch((e) => {
            if (id !== seqObj.n) return
            setError(String((e && e.message) || e)); setLoading(false)
          })
      }, [sessionId, page, searchQ, domain, sub, cat, sort, dir, seq])
      React.useEffect(() => { load() }, [load])
      const [recent, setRecent] = React.useState(null)
      // 组头默认收起：会话内 state，不进 localStorage（容器刷新即回默认，保持简单）。
      const [recentOpen, setRecentOpen] = React.useState(false)
      React.useEffect(() => {
        host.call('ascend-kb-recent-cases', { sessionId: sessionId })
          .then((r) => setRecent(r && Array.isArray(r.recent) ? r.recent : []))
          .catch(() => setRecent([]))
      }, [sessionId])

      // 详情（替换列表，不是弹窗）：字段从 case 本体读，端点单独一条。
      const [detail, setDetail] = React.useState(null)   // { file, id }
      const [detailData, setDetailData] = React.useState(null)
      const [detailLoading, setDetailLoading] = React.useState(false)
      const [detailError, setDetailError] = React.useState(null)
      const [copied, setCopied] = React.useState(false)
      const [copiedReset, setCopiedReset] = React.useState(null)
      const openDetail = React.useCallback((file, id) => {
        setDetail({ file: file, id: id }); setDetailData(null); setDetailError(null); setDetailLoading(true)
        if (props.onDetailChange) props.onDetailChange({ kind: 'case', file: file, id: id })
        host.call('ascend-kb-entry-detail', { sessionId: sessionId, file: file, id: id })
          .then((payload) => {
            if (payload && payload.ok === true) { setDetailData(payload.entry); setDetailLoading(false) }
            else { setDetailError(String((payload && payload.message) || '读不到 case 本体')); setDetailLoading(false) }
          })
          .catch((e) => { setDetailError(String((e && e.message) || e)); setDetailLoading(false) })
      }, [sessionId])
      const closeDetail = React.useCallback(() => {
        setDetail(null); setDetailData(null); setDetailError(null); setDetailLoading(false)
        if (props.onDetailChange) props.onDetailChange(null)
      }, [])
      // 返回语义：由跳转进来的详情，返回键回退跳转栈而不是回列表。
      const closeOrBack = React.useCallback(() => {
        if (props.jumpDepth > 0 && props.onJumpBack) props.onJumpBack()
        else closeDetail()
      }, [props.jumpDepth, props.onJumpBack, closeDetail])
      // 跳转落点：从案例分段（或相关词条链）跳过来时，挂载即打开目标词条详情。
      // 跳转只带 id 不带路径：ref-detail 端点会按 id 扫顶层目录兜底。
      const jumpTarget = props && props.jumpTarget
      React.useEffect(() => {
        if (jumpTarget && jumpTarget.kind === 'ref' && jumpTarget.id) {
          openDetail(jumpTarget.file || ('references/' + jumpTarget.id + '.yaml'), jumpTarget.id)
        }
      }, [jumpTarget && jumpTarget.n])
      const copyId = React.useCallback(() => {
        if (!detailData) return
        kbCopyText(detailData.id).then((ok) => {
          setCopied(!!ok)
          if (copiedReset) clearTimeout(copiedReset)
          setCopiedReset(setTimeout(() => setCopied(false), 2000))
        })
      }, [detailData, copiedReset])

      const openInEditor = React.useCallback((file) => {
        host.call('ascend-open-evidence', { sessionId: sessionId, path: file })
      }, [sessionId])

      const totalPages = data && data.total > 0 ? Math.ceil(data.total / (data.page_size || 50)) : 1
      const rows = data && Array.isArray(data.rows) ? data.rows : []

      if (detail) {
        // 详情视图：替换列表。返回保留列表的筛选与页码——它们还在各 state 里。
        const e = detailData
        return React.createElement('div', { className: 'sleu-kb-entries' },
          React.createElement('div', { className: 'sleu-kb-back' },
            React.createElement('button', { type: 'button', style: KB_BTN, onClick: closeOrBack },
              props.jumpDepth > 0 ? '← 返回上一层' : '← 返回列表')),
          detailLoading ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 18, marginBottom: 8 } })))
            : null,
          detailError && !detailLoading
            ? React.createElement('div', { className: 'sleu-kb-empty' },
              'case 本体读不到：' + detailError + '。列表行还在，点「← 返回列表」继续浏览。')
            : null,
          e ? React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-item-head', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-item-id', style: { fontSize: 'var(--t-md)' } }, e.id),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 0 } },
                React.createElement('button', { type: 'button', style: KB_BTN, onClick: copyId },
                  copied ? '已复制' : '复制 case id'),
                React.createElement('button', { type: 'button', style: KB_BTN,
                  onClick: () => openInEditor(e.file) }, '打开文件')),
            ),
            e.title ? React.createElement('div', { className: 'sleu-kb-card-t', style: { marginTop: 6, lineHeight: 'var(--lh-base)' } }, e.title) : null,
            React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 10 } },
              React.createElement(KbSourceBadge, { sourceSession: e.source_session }),
              e.domain === 'hardware'
                ? React.createElement('span', { className: 'sleu-kb-badge' }, e.category)
                : React.createElement(KbCatBadge, { category: e.category }),
              e.severity === 'data-loss-risk' ? React.createElement('span', { className: 'sleu-kb-badge is-sev-data-loss-risk' }, '数据风险')
                : (e.severity === 'service-affecting' ? React.createElement('span', { className: 'sleu-kb-badge is-sev-service-affecting' }, '需重启') : null),
              e.verification ? React.createElement('span', { className: 'sleu-kb-badge' }, e.verification) : null,
              e.compat ? React.createElement('span', { className: 'sleu-kb-badge is-compat' }, e.compat) : null),
            // 来源说明：外部导入的条目没有诊断 session，这里把这一层说破，不让人去找。
            !e.source_session ? React.createElement('div', { className: 'sleu-kb-note', style: { marginTop: 6 } },
              '没有诊断 session；由 issue-ingest / groom 导入，source_session 缺省。') : null,
            React.createElement('div', { className: 'sleu-kb-meta' },
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '命名空间'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.ns || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '性质'),
                // hardware 条目的 category 承载的是域名，如实写域路径，不冒充三性质。
                React.createElement('div', { className: 'sleu-kb-meta-v' },
                  e.domain === 'hardware' ? (e.domain + '/' + (e.category || '—')) : (e.category || '—'))),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '评分'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.score !== null && e.score !== undefined ? Number(e.score).toFixed(2) : '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '验证'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.verification || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '兼容'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.compat || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '文件路径'),
                React.createElement('div', { className: 'sleu-kb-meta-v sleu-mono' }, e.file))),
            // 关联先验知识：case 的 ref_knowledge（CI 强校验引用存在性，点过去必命中）。
            (e.ref_knowledge || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '关联先验知识'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.ref_knowledge.map((x, i) => React.createElement('button', {
                  key: x.ref + '-' + i, type: 'button', className: 'sleu-kb-chip',
                  onClick: () => { if (props.onJumpRef) props.onJumpRef(x.ref) },
                },
                  React.createElement('span', { className: 'sleu-kb-seg-count' }, REF_ROLE_LABEL[x.role] || x.role || '关联'),
                  x.ref)))) : null,
            Array.isArray(e.symptoms) && e.symptoms.length
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, '症状'),
                React.createElement('ul', { className: 'sleu-kb-diag' },
                  e.symptoms.map((s, i) => React.createElement('li', { key: i }, s))))
              : null,
            e.quickly_check && (e.quickly_check.primary || e.quickly_check.fallback)
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, 'quickly_check'),
                e.quickly_check.primary
                  ? React.createElement(React.Fragment, null,
                    React.createElement('div', { className: 'sleu-kb-sec-n' }, 'primary' + (e.quickly_check.primary.rank_selector ? ' · ' + e.quickly_check.primary.rank_selector : '')),
                    React.createElement(KbCopyPre, { text: e.quickly_check.primary.command_template
                      + (e.quickly_check.primary.expected ? '\n期望匹配：' + e.quickly_check.primary.expected : '') }))
                  : null,
                e.quickly_check.fallback
                  ? React.createElement(React.Fragment, null,
                    React.createElement('div', { className: 'sleu-kb-sec-n' }, 'fallback' + (e.quickly_check.fallback.rank_selector ? ' · ' + e.quickly_check.fallback.rank_selector : '')),
                    React.createElement(KbCopyPre, { text: e.quickly_check.fallback.command_template
                      + (e.quickly_check.fallback.expected ? '\n期望匹配：' + e.quickly_check.fallback.expected : '') }))
                  : null)
              : null,
            Array.isArray(e.diagnosis) && e.diagnosis.length
              ? React.createElement('div', { className: 'sleu-kb-sec' },
                React.createElement('div', { className: 'sleu-kb-sec-t' }, '诊断步骤'),
                React.createElement('ol', { className: 'sleu-kb-diag' },
                  e.diagnosis.map((s, i) => React.createElement('li', { key: i },
                    s.check + (s.expected ? '（' + s.expected + '）' : '')))))
              : null,
            e.root_cause ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '根因'),
              React.createElement('div', { className: 'sleu-kb-sec-n', style: { lineHeight: 'var(--lh-base)', color: 'var(--dsw-alias-label-primary)', fontSize: 'var(--t-sm)' } }, e.root_cause)) : null,
            e.fix ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '修复'),
              React.createElement('div', { className: 'sleu-kb-sec-n', style: { lineHeight: 'var(--lh-base)', color: 'var(--dsw-alias-label-primary)', fontSize: 'var(--t-sm)' } }, e.fix),
              e.severity === 'data-loss-risk'
                ? React.createElement('div', { className: 'sleu-kb-note', style: { color: 'var(--c-red)', marginTop: 6 } },
                  'data-loss-risk：先停训练、保留现场、通知 owner，不直接应用修复。')
                : (e.fix_side_effects && e.fix_side_effects.length
                  ? React.createElement('div', { className: 'sleu-kb-note', style: { color: 'var(--c-amber)', marginTop: 6 } },
                    'fix 副作用：' + e.fix_side_effects.join('、') + '。')
                  : null)) : null)
            : null,
        )
      }

      const recentRows = Array.isArray(recent) ? recent : null
      return React.createElement('div', { className: 'sleu-kb-entries' },
        React.createElement('div', { className: 'sleu-kb-search' },
          React.createElement('span', { 'aria-hidden': 'true', style: { color: 'var(--dsw-alias-label-secondary)' } }, '⌕'),
          React.createElement('input', {
            type: 'search', placeholder: '搜索 id / 标题 / 症状 / 报错字面量', value: searchInput,
            'aria-label': '搜索知识库条目',
            onChange: (ev) => setSearchInput(ev.target.value),
          }),
          React.createElement('kbd', null, '/')),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '域'),
          [['', '全部'], ['software', '软件侧'], ['hardware', '硬件侧']].map(p =>
            React.createElement('button', { key: p[0] || 'all', type: 'button', className: 'sleu-kb-chip', 'data-on': domain === p[0] ? '1' : '0',
              onClick: () => { setDomain(p[0]); setSub(''); setCat(''); setPage(1) } }, p[1]))),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, domain === 'hardware' ? '域' : '框架'),
          (data && Array.isArray(data.subs) ? data.subs : []).map(s =>
            React.createElement('button', { key: s.name, type: 'button', className: 'sleu-kb-chip', 'data-on': sub === s.name ? '1' : '0',
              onClick: () => { setSub(s.name); setPage(1) } },
              s.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, s.count)))),
        // 性质行只对软件侧条目有意义（hardware 条目的 category 承载域名），硬件侧整行隐藏。
        domain !== 'hardware'
          ? React.createElement('div', { className: 'sleu-kb-chips' },
            React.createElement('span', { className: 'sleu-kb-chips-label' }, '性质'),
            React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': cat === '' ? '1' : '0',
              onClick: () => { setCat(''); setPage(1) } }, '全部'),
            (data && Array.isArray(data.categories) ? data.categories : []).map(c =>
              React.createElement('button', { key: c, type: 'button', className: 'sleu-kb-chip', 'data-on': cat === c ? '1' : '0',
                onClick: () => { setCat(c); setPage(1) } }, c)))
          : null,
        error && !loading
          ? React.createElement('div', { className: 'sleu-kb-banner is-err', role: 'status' },
            React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
            React.createElement('div', { className: 'sleu-kb-bmain' },
              React.createElement('div', null, '条目读不到：' + error),
              React.createElement('div', { className: 'sleu-kb-bhint' }, '先跑 python3 scripts/build_index.py 生成读侧视图，再刷新本页。')))
          : null,
        loading && !data
          ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 64, marginBottom: 10 } })))
          : null,
        data && data.ok === false
          ? React.createElement('div', { className: 'sleu-kb-empty' }, '条目读不到：' + String(data.message || '') + (data.hint ? '。' + data.hint + '。' : ''))
          : null,
        data && data.ok !== false && recentRows && recentRows.length
          ? React.createElement(React.Fragment, null,
            // 组头默认收起（React state，不持久化）：展开是主动动作，不把一批收尾条目
            // 永远压在筛选与列表之间。右侧给条数与最近一批的日期。
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('button', {
                type: 'button', className: 'sleu-kb-fold', 'aria-expanded': recentOpen ? 'true' : 'false',
                onClick: () => setRecentOpen(!recentOpen),
              },
                React.createElement('span', { className: 'sleu-kb-fold-arrow', 'aria-hidden': 'true' }, recentOpen ? '▾' : '▸'),
                React.createElement('span', { className: 'sleu-kb-group-t' }, '最近入库'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  recentRows.length + ' 条 · 最近 ' + kbStamp(recentRows[0].at)))),
            recentOpen ? recentRows.map((r, i) => React.createElement('div', {
              key: r.id + '-' + i, className: 'sleu-kb-item',
              onClick: () => { if (r.file) openDetail(r.file, r.id) },
              role: r.file ? 'button' : undefined, tabIndex: r.file ? 0 : undefined,
              onKeyDown: (ev) => { if (r.file && (ev.key === 'Enter' || ev.key === ' ')) { ev.preventDefault(); openDetail(r.file, r.id) } },
              style: r.file ? null : { cursor: 'default' },
            },
              React.createElement('div', { className: 'sleu-kb-item-head' },
                React.createElement('span', { className: 'sleu-kb-item-id' }, r.id),
                r.at ? React.createElement('span', { className: 'sleu-kb-item-score' }, kbAgo(r.at)) : null),
              React.createElement('div', { className: 'sleu-kb-badges' },
                React.createElement(KbCatBadge, { category: r.category })))) : null)
          : null,
        data && data.ok !== false
          ? React.createElement(React.Fragment, null,
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('span', { className: 'sleu-kb-group-t' }, '全部条目'),
              React.createElement('div', { className: 'sleu-kb-sortctl' },
                React.createElement('select', { className: 'sleu-kb-select', style: { minWidth: 0, appearance: 'auto' },
                  'aria-label': '排序方式', value: sort,
                  onChange: (ev) => {
                    const k = ev.target.value
                    setSort(k); setDir(k === 'id' ? 'asc' : 'desc'); setPage(1)
                  } },
                  React.createElement('option', { value: 'score' }, '评分'),
                  React.createElement('option', { value: 'time' }, '时间'),
                  React.createElement('option', { value: 'id' }, 'id')),
                React.createElement('button', {
                  type: 'button', className: 'sleu-kb-chip', 'aria-label': '排序方向',
                  title: dir === 'desc' ? '倒序（点击切换为顺序）' : '顺序（点击切换为倒序）',
                  onClick: () => { setDir(dir === 'desc' ? 'asc' : 'desc'); setPage(1) },
                }, dir === 'desc' ? '↓ 倒序' : '↑ 顺序'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  (data.total === data.count ? data.count + ' 条' : data.total + ' 条 / 全库 ' + data.count + ' 条')))),
            rows.map(e => React.createElement(KbEntryRow, { key: e.id, entry: e, dateKey: sort === 'time' ? 'date' : '', onOpen: () => openDetail(e.file, e.id) })),
            rows.length === 0
              ? React.createElement('div', { className: 'sleu-kb-empty' }, '没有命中的条目。换个搜索词，或清掉筛选 chips。')
              : null,
            React.createElement('div', { className: 'sleu-kb-pager' },
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page <= 1 || loading,
                onClick: () => setPage(page - 1) }, '上一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, page + ' / ' + totalPages),
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page >= totalPages || loading,
                onClick: () => setPage(page + 1) }, '下一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, (data.page_size || 50) + ' 条/页')),
            React.createElement('div', { className: 'sleu-kb-status' + (data.synced === true ? ' is-ok' : (data.index_rev ? ' is-stale' : '')) },
              React.createElement('i', { 'aria-hidden': 'true' }),
              React.createElement('span', null,
                '索引 ' + (data.index_rev || '未知') + ' · ' + data.count + ' 条 · '
                + (data.synced === true ? '与远端一致' : (data.index_rev ? '落后 origin/main，跑 python3 scripts/rebuild_generated.py --sync 后合并' : 'git 读不到，比不了远端')))))
          : null,
      )
    }

    // 知识库 tab 的分段：同步设置（原页面）与条目浏览。分段状态不进 URL，切走再回来
    // 由 React 状态保留；条目视图的数据自己有缓存，切分段不重读。
    // ── 先验知识视图（reference 背景类）────────────────────────────────────
    // v1 范围 = summary 索引的背景类三型；summary 本身就是知识内容，列表行两行截断
    // 让多数条目不用点开就能扫到答案；查表类不在此视图（浏览单元是族表）。
    // ── 词条本体的 content 渲染 ────────────────────────────────────────────
    // 三型三形态：fact=claim/evidence/details、methodology=flow[] 步骤、
    // tool=invocation/commands/output_meaning/pitfalls。结论展开，证据与细节默认收起。
    // 代码块 + 右上角一键复制：命令在词条里出现的意义就是要被拿去执行。
    function KbCopyPre(props) {
      const [copied, setCopied] = React.useState(false)
      const [reset, setReset] = React.useState(null)
      const copy = () => {
        kbCopyText(String(props.text || '')).then((ok) => {
          setCopied(!!ok)
          if (reset) clearTimeout(reset)
          setReset(setTimeout(() => setCopied(false), 2000))
        })
      }
      return React.createElement('div', { className: 'sleu-kb-pre-wrap' },
        React.createElement('pre', { className: 'sleu-kb-pre', style: props.style || null }, String(props.text || '')),
        React.createElement('button', {
          type: 'button', className: 'sleu-kb-pre-copy', onClick: copy, 'aria-label': '复制命令',
        }, copied ? '已复制' : '复制'))
    }

    // ref_knowledge.role → 中文标签；未登记的 role 原样显示（不丢数据）。
    const REF_ROLE_LABEL = {
      'signature-source': '签名来源',
      'fix-methodology': '修复方法论',
      'root-cause-context': '根因背景',
    }

    function kbMdLite(text) {
      // 轻量渲染：只处理 **粗体** 与 `code` 两种标记（词条正文的高频用法）；
      // 其余字符原样，不引 markdown 库。
      const s = String(text || '')
      const out = []
      const re = /(\*\*[^*]+\*\*|`[^`]+`)/g
      let last = 0
      let m = null
      let k = 0
      while ((m = re.exec(s)) !== null) {
        if (m.index > last) out.push(s.slice(last, m.index))
        if (m[0].charCodeAt(0) === 42) out.push(React.createElement('strong', { key: k++ }, m[0].slice(2, -2)))
        else out.push(React.createElement('code', { key: k++, className: 'sleu-kb-inline-code' }, m[0].slice(1, -1)))
        last = m.index + m[0].length
      }
      if (last < s.length) out.push(s.slice(last))
      return out
    }

    function KbRefFold(props) {
      const [open, setOpen] = React.useState(false)
      return React.createElement('div', { className: 'sleu-kb-sec' },
        React.createElement('button', {
          type: 'button', className: 'sleu-kb-fold', 'aria-expanded': open ? 'true' : 'false',
          onClick: () => setOpen(!open),
        },
          React.createElement('span', { className: 'sleu-kb-fold-arrow', 'aria-hidden': 'true' }, open ? '▾' : '▸'),
          React.createElement('span', { className: 'sleu-kb-group-t' }, props.label)),
        open ? React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 8 } }, props.children) : null)
    }

    function KbRefContent(props) {
      const c = props.content
      if (!c || typeof c !== 'object') return null
      const isFact = c.claim !== undefined || c.evidence !== undefined
      const isFlow = Array.isArray(c.flow)
      const isTool = c.tool_name !== undefined || c.invocation !== undefined || c.commands !== undefined
      const TABLE_KEYS = ['errors', 'patterns', 'variables', 'matrix', 'side_effects']
      const tables = TABLE_KEYS.filter(k => Array.isArray(c[k]) && c[k].length
        && c[k].every(x => x === null || typeof x !== 'object' ? false : true))
      if (!isFact && !isFlow && !isTool && !tables.length) return null
      const list = (arr) => React.createElement('ul', { className: 'sleu-kb-diag' },
        arr.map((x, i) => React.createElement('li', { key: i }, kbMdLite(x))))
      const steps = isFlow ? c.flow.filter(x => x && typeof x === 'object') : []
      return React.createElement('div', null,
        isFact ? React.createElement(React.Fragment, null,
          c.claim ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '结论'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)' } }, kbMdLite(c.claim))) : null,
          c.details ? React.createElement(KbRefFold, { label: '细节' }, kbMdLite(c.details)) : null,
          c.evidence ? React.createElement(KbRefFold, { label: '原文证据' }, kbMdLite(c.evidence)) : null)
          : null,
        isFlow ? React.createElement('div', { className: 'sleu-kb-sec' },
          React.createElement('div', { className: 'sleu-kb-sec-t' }, '排查步骤'),
          steps.map((s, i) => React.createElement('div', { key: i, style: { marginTop: 10 } },
            React.createElement('div', { style: { fontWeight: 700, fontSize: 'var(--t-sm)' } },
              'Step ' + (s.step != null ? s.step : i + 1) + ' · ' + kbMdLite(s.name || '')),
            s.action ? React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } }, kbMdLite(s.action)) : null,
            s.check ? React.createElement(KbCopyPre, { text: s.check }) : null,
            s.when_to_use ? React.createElement('div', { className: 'sleu-kb-note', style: { marginTop: 4 } }, '适用：' + s.when_to_use) : null)))
          : null,
        tables.length ? React.createElement(React.Fragment, null,
          tables.map(k => React.createElement('div', { key: k, className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '族表 · ' + k),
            React.createElement('div', null, c[k].filter(x => x && typeof x === 'object').map((r, i) => {
              const keys = Object.keys(r)
              const headKey = keys.find(kk => kk !== undefined && String(r[kk]).length > 0) || keys[0]
              const head = headKey ? String(r[headKey]) : '#' + (i + 1)
              const rest = keys.filter(kk => kk !== headKey && r[kk] !== null && r[kk] !== undefined
                && !(Array.isArray(r[kk]) && !r[kk].length) && String(Array.isArray(r[kk]) ? r[kk].join(' / ') : r[kk]).length > 0)
              return React.createElement('div', { key: i, style: { marginTop: 10 } },
                React.createElement('div', { style: { fontWeight: 700, fontSize: 'var(--t-sm)' } },
                  React.createElement('code', { className: 'sleu-kb-inline-code' }, head)),
                React.createElement('div', { style: { marginTop: 4, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } },
                  rest.map(kk => React.createElement('div', { key: kk },
                    React.createElement('span', { style: { color: 'var(--dsw-alias-label-secondary)' } }, kk + '：'),
                    kbMdLite(Array.isArray(r[kk]) ? r[kk].join(' / ') : String(r[kk])))))
              )
            }))))) : null,
        isTool ? React.createElement(React.Fragment, null,
          c.tool_name ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '工具'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)' } }, kbMdLite(c.tool_name))) : null,
          c.invocation ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '使用场景'),
            React.createElement('div', { className: 'sleu-kb-md', style: { marginTop: 6, fontSize: 'var(--t-sm)', lineHeight: 'var(--lh-base)' } }, kbMdLite(c.invocation))) : null,
          c.commands && typeof c.commands === 'object' && !Array.isArray(c.commands) ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '命令'),
            Object.keys(c.commands).map(k => React.createElement('div', { key: k, style: { marginTop: 8 } },
              React.createElement('div', { className: 'sleu-kb-sec-n' }, k),
              React.createElement(KbCopyPre, { text: String(c.commands[k]) })))) : null,
          Array.isArray(c.output_meaning) && c.output_meaning.length ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '产物与含义'),
            list(c.output_meaning)) : null,
          Array.isArray(c.pitfalls) && c.pitfalls.length ? React.createElement('div', { className: 'sleu-kb-sec' },
            React.createElement('div', { className: 'sleu-kb-sec-t' }, '坑'),
            React.createElement('ul', { className: 'sleu-kb-diag' },
              c.pitfalls.map((x, i) => React.createElement('li', { key: i, style: { color: 'var(--c-amber)' } }, kbMdLite(x))))) : null,
          c.details ? React.createElement(KbRefFold, { label: '细节' }, kbMdLite(c.details)) : null)
          : null)
    }

    function KbRefEntryRow(props) {
      const e = props.entry
      return React.createElement('div', {
        className: 'sleu-kb-item', role: 'button', tabIndex: 0,
        onClick: props.onOpen,
        onKeyDown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); props.onOpen() } },
      },
        React.createElement('div', { className: 'sleu-kb-item-head' },
          React.createElement('span', { className: 'sleu-kb-item-id' }, e.id),
          React.createElement('span', { className: 'sleu-kb-item-score' },
            (props.dateKey === 'verified' && e.verified) ? e.verified : null),
          React.createElement('span', { className: 'sleu-kb-badge' }, e.type || '—')),
        e.title ? React.createElement('div', { className: 'sleu-kb-item-title' }, e.title) : null,
        e.summary ? React.createElement('div', { className: 'sleu-kb-item-title', style: { color: 'var(--dsw-alias-label-secondary)', fontSize: 'var(--t-sm)' } }, e.summary) : null,
        e.platforms && e.platforms.length
          ? React.createElement('div', { className: 'sleu-kb-badges' },
            e.platforms.map(p => React.createElement('span', { key: p, className: 'sleu-kb-badge' }, p)))
          : null,
      )
    }

    function KbRefEntriesView(props) {
      const sessionId = props && props.sessionId ? String(props.sessionId) : null
      const [data, setData] = React.useState(null)
      const [loading, setLoading] = React.useState(true)
      const [error, setError] = React.useState(null)
      const [page, setPage] = React.useState(1)
      const [type, setType] = React.useState('')
      const [platform, setPlatform] = React.useState('')
      const [searchInput, setSearchInput] = React.useState('')
      const [searchQ, setSearchQ] = React.useState('')
      const [sort, setSort] = React.useState('id')
      const [dir, setDir] = React.useState('asc')
      React.useEffect(() => {
        const t = setTimeout(() => { setSearchQ(String(searchInput || '').trim()); setPage(1) }, 250)
        return () => clearTimeout(t)
      }, [searchInput])
      const [seq] = React.useState(() => ({ n: 0 }))
      const load = React.useCallback(() => {
        const seqObj = (seq && typeof seq === 'object') ? seq : { n: 0 }
        const id = ++seqObj.n
        host.call('ascend-ref-list', { sessionId: sessionId, page: page, search: searchQ, type: type, platform: platform, sort: sort, order: dir })
          .then((payload) => {
            if (id !== seqObj.n) return
            setData(payload); setLoading(false); setError(null)
          })
          .catch((e) => {
            if (id !== seqObj.n) return
            setError(String((e && e.message) || e)); setLoading(false)
          })
      }, [sessionId, page, searchQ, type, platform, sort, dir, seq])
      React.useEffect(() => { load() }, [load])

      const [detail, setDetail] = React.useState(null)
      const [detailData, setDetailData] = React.useState(null)
      const [detailLoading, setDetailLoading] = React.useState(false)
      const [detailError, setDetailError] = React.useState(null)
      const [copied, setCopied] = React.useState(false)
      const [copiedReset, setCopiedReset] = React.useState(null)
      const openDetail = React.useCallback((file, id) => {
        setDetail({ file: file }); setDetailData(null); setDetailError(null); setDetailLoading(true)
        if (props.onDetailChange) props.onDetailChange({ kind: 'ref', file: file, id: id })
        host.call('ascend-ref-detail', { sessionId: sessionId, file: file, id: id })
          .then((payload) => {
            if (payload && payload.ok === true) { setDetailData(payload.entry); setDetailLoading(false) }
            else { setDetailError(String((payload && payload.message) || '读不到词条本体')); setDetailLoading(false) }
          })
          .catch((e) => { setDetailError(String((e && e.message) || e)); setDetailLoading(false) })
      }, [sessionId])
      const closeDetail = React.useCallback(() => {
        setDetail(null); setDetailData(null); setDetailError(null); setDetailLoading(false)
        if (props.onDetailChange) props.onDetailChange(null)
      }, [])
      // 返回语义：由跳转进来的详情，返回键回退跳转栈而不是回列表。
      const closeOrBack = React.useCallback(() => {
        if (props.jumpDepth > 0 && props.onJumpBack) props.onJumpBack()
        else closeDetail()
      }, [props.jumpDepth, props.onJumpBack, closeDetail])
      // 跳转落点：从案例分段（或相关词条链）跳过来时，挂载即打开目标词条详情。
      // 跳转只带 id 不带路径：ref-detail 端点会按 id 扫顶层目录兜底。
      const jumpTarget = props && props.jumpTarget
      React.useEffect(() => {
        if (jumpTarget && jumpTarget.kind === 'ref' && jumpTarget.id) {
          openDetail(jumpTarget.file || ('references/' + jumpTarget.id + '.yaml'), jumpTarget.id)
        }
      }, [jumpTarget && jumpTarget.n])
      const copyId = React.useCallback(() => {
        if (!detailData) return
        kbCopyText(detailData.id).then((ok) => {
          setCopied(!!ok)
          if (copiedReset) clearTimeout(copiedReset)
          setCopiedReset(setTimeout(() => setCopied(false), 2000))
        })
      }, [detailData, copiedReset])
      const openInEditor = React.useCallback((file) => {
        host.call('ascend-open-evidence', { sessionId: sessionId, path: file })
      }, [sessionId])

      const totalPages = data && data.total > 0 ? Math.ceil(data.total / (data.page_size || 50)) : 1
      const rows = data && Array.isArray(data.rows) ? data.rows : []

      if (detail) {
        const e = detailData
        return React.createElement('div', { className: 'sleu-kb-entries' },
          React.createElement('div', { className: 'sleu-kb-back' },
            React.createElement('button', { type: 'button', style: KB_BTN, onClick: closeOrBack },
              props.jumpDepth > 0 ? '← 返回上一层' : '← 返回列表')),
          detailLoading ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 18, marginBottom: 8 } })))
            : null,
          detailError && !detailLoading
            ? React.createElement('div', { className: 'sleu-kb-empty' },
              '词条本体读不到：' + detailError + '。索引行还在，点「← 返回列表」继续浏览。')
            : null,
          e ? React.createElement('div', null,
            React.createElement('div', { className: 'sleu-kb-item-head', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-item-id', style: { fontSize: 'var(--t-md)' } }, e.id),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 0 } },
                React.createElement('button', { type: 'button', style: KB_BTN, onClick: copyId },
                  copied ? '已复制' : '复制 id'),
                React.createElement('button', { type: 'button', style: KB_BTN,
                  onClick: () => openInEditor(e.file) }, '打开文件')),
            ),
            e.title ? React.createElement('div', { className: 'sleu-kb-card-t', style: { marginTop: 6, lineHeight: 'var(--lh-base)' } }, e.title) : null,
            React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 10 } },
              React.createElement('span', { className: 'sleu-kb-badge' }, e.type || '—'),
              e.status ? React.createElement('span', { className: 'sleu-kb-badge' }, e.status) : null,
              e.last_verified ? React.createElement('span', { className: 'sleu-kb-badge' }, '验证 ' + e.last_verified) : null,
              (e.platforms || []).map(p => React.createElement('span', { key: p, className: 'sleu-kb-badge' }, p))),
            e.summary ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '摘要'),
              React.createElement('div', { style: { marginTop: 6, fontSize: 'var(--t-md)', lineHeight: 'var(--lh-prose)', color: 'var(--dsw-alias-label-primary)' } }, e.summary)) : null,
            React.createElement(KbRefContent, { content: e.content }),
            (e.frameworks || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '关联框架 / 工具'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.frameworks.map(f => React.createElement('span', { key: f, className: 'sleu-kb-badge' }, f)))) : null,
            (e.sources || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '来源'),
              React.createElement('ul', { className: 'sleu-kb-diag' },
                e.sources.map((s, i) => React.createElement('li', { key: i },
                  (s.type || '来源') + (s.verification ? '（' + s.verification + '）' : '')
                  + (s.fetched_at ? ' · ' + s.fetched_at : '')
                  + (s.url ? '：' : '') + (s.url || '')))))
              : null,
            (e.related_references || []).length ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '相关词条'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.related_references.map(rr => React.createElement('button', {
                  key: rr, type: 'button', className: 'sleu-kb-chip sleu-mono',
                  onClick: () => { if (props.onJumpRef) props.onJumpRef(rr) },
                }, rr)))) : null,
            // 来源案例：methodology 等词条记着它是从哪些 case 提炼的，可点回案例详情。
            (e.sources || []).some(s => s.cases && s.cases.length) ? React.createElement('div', { className: 'sleu-kb-sec' },
              React.createElement('div', { className: 'sleu-kb-sec-t' }, '来源案例'),
              React.createElement('div', { className: 'sleu-kb-badges', style: { marginTop: 8 } },
                e.sources.filter(s => s.cases && s.cases.length)
                  .flatMap(s => s.cases)
                  .map((cid, i) => React.createElement('button', {
                    key: cid + '-' + i, type: 'button', className: 'sleu-kb-chip sleu-mono',
                    onClick: () => { if (props.onJumpCase) props.onJumpCase(cid) },
                  }, cid)))) : null,
            React.createElement('div', { className: 'sleu-kb-meta' },
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '类型'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.type || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '状态'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.status || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '最后验证'),
                React.createElement('div', { className: 'sleu-kb-meta-v' }, e.last_verified || '—')),
              React.createElement('div', null,
                React.createElement('div', { className: 'sleu-kb-meta-k' }, '文件路径'),
                React.createElement('div', { className: 'sleu-kb-meta-v sleu-mono' }, e.file))))
            : null,
        )
      }

      return React.createElement('div', { className: 'sleu-kb-entries' },
        React.createElement('div', { className: 'sleu-kb-search' },
          React.createElement('span', { 'aria-hidden': 'true', style: { color: 'var(--dsw-alias-label-secondary)' } }, '⌕'),
          React.createElement('input', {
            type: 'search', placeholder: '搜索 id / 标题 / 摘要', value: searchInput,
            'aria-label': '搜索先验知识条目',
            onChange: (ev) => setSearchInput(ev.target.value),
          })),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '类型'),
          React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': type === '' ? '1' : '0',
            onClick: () => { setType(''); setPage(1) } }, '全部'),
          (data && Array.isArray(data.types) ? data.types : []).map(t =>
            React.createElement('button', { key: t.name, type: 'button', className: 'sleu-kb-chip', 'data-on': type === t.name ? '1' : '0',
              onClick: () => { setType(t.name); setPage(1) } },
              t.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, t.count)))),
        React.createElement('div', { className: 'sleu-kb-chips' },
          React.createElement('span', { className: 'sleu-kb-chips-label' }, '平台'),
          React.createElement('button', { type: 'button', className: 'sleu-kb-chip', 'data-on': platform === '' ? '1' : '0',
            onClick: () => { setPlatform(''); setPage(1) } }, '全部平台'),
          (data && Array.isArray(data.platforms) ? data.platforms : []).map(p =>
            React.createElement('button', { key: p.name, type: 'button', className: 'sleu-kb-chip', 'data-on': platform === p.name ? '1' : '0',
              onClick: () => { setPlatform(p.name); setPage(1) } },
              p.name, React.createElement('span', { className: 'sleu-kb-seg-count' }, p.count)))),
        error && !loading
          ? React.createElement('div', { className: 'sleu-kb-banner is-err', role: 'status' },
            React.createElement('span', { className: 'sleu-kb-bdot', 'aria-hidden': 'true' }),
            React.createElement('div', { className: 'sleu-kb-bmain' },
              React.createElement('div', null, '先验知识读不到：' + error),
              React.createElement('div', { className: 'sleu-kb-bhint' }, '先跑 python3 scripts/build_ref_summary_index.py 生成索引，再刷新本页。')))
          : null,
        loading && !data
          ? React.createElement('div', { style: { marginTop: 16 } },
            [0, 1, 2].map(i => React.createElement('div', { key: i, className: 'sleu-skel', style: { height: 72, marginBottom: 10 } })))
          : null,
        data && data.ok === false
          ? React.createElement('div', { className: 'sleu-kb-empty' }, '先验知识读不到：' + String(data.message || '') + (data.hint ? '。' + data.hint + '。' : ''))
          : null,
        data && data.ok !== false
          ? React.createElement(React.Fragment, null,
            React.createElement('div', { className: 'sleu-kb-group' },
              React.createElement('span', { className: 'sleu-kb-group-t' }, '全部词条'),
              React.createElement('div', { className: 'sleu-kb-sortctl' },
                React.createElement('select', { className: 'sleu-kb-select', style: { minWidth: 0, appearance: 'auto' },
                  'aria-label': '排序方式', value: sort,
                  onChange: (ev) => {
                    const k = ev.target.value
                    setSort(k); setDir(k === 'verified' ? 'desc' : 'asc'); setPage(1)
                  } },
                  React.createElement('option', { value: 'id' }, 'id'),
                  React.createElement('option', { value: 'verified' }, '验证时间')),
                React.createElement('button', {
                  type: 'button', className: 'sleu-kb-chip', 'aria-label': '排序方向',
                  title: dir === 'desc' ? '倒序（点击切换为顺序）' : '顺序（点击切换为倒序）',
                  onClick: () => { setDir(dir === 'desc' ? 'asc' : 'desc'); setPage(1) },
                }, dir === 'desc' ? '↓ 倒序' : '↑ 顺序'),
                React.createElement('span', { className: 'sleu-kb-group-n' },
                  (data.total === data.count ? data.count + ' 条' : data.total + ' 条 / 全库 ' + data.count + ' 条')))),
            rows.map(e => React.createElement(KbRefEntryRow, { key: e.id, entry: e, dateKey: sort === 'verified' ? 'verified' : '',
              onOpen: () => openDetail(e.file || ('references/' + (e.type || '') + 's/' + e.id + '.yaml'), e.id.split('#')[0]) })),
            rows.length === 0
              ? React.createElement('div', { className: 'sleu-kb-empty' }, '没有命中的词条。换个搜索词，或清掉筛选 chips。')
              : null,
            React.createElement('div', { className: 'sleu-kb-pager' },
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page <= 1 || loading,
                onClick: () => setPage(page - 1) }, '上一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, page + ' / ' + totalPages),
              React.createElement('button', { type: 'button', style: KB_BTN, disabled: page >= totalPages || loading,
                onClick: () => setPage(page + 1) }, '下一页'),
              React.createElement('span', { className: 'sleu-kb-pager-n' }, (data.page_size || 50) + ' 条/页')))
          : null,
      )
    }

    function KbKnowledgeView(props) {
      const [seg, setSeg] = React.useState('sync')
      const [count, setCount] = React.useState(null)
      const [refCount, setRefCount] = React.useState(null)
      // 跨分段跳转栈：每一层记「从哪个分段跳的 + 当时打开的详情」。「← 返回上一层」
      // 逐层回退并恢复当时的详情；不持久化（切走即清）。
      const [navStack, setNavStack] = React.useState([])
      // 当前详情镜像：跳转时压栈要用（各视图经 onDetailChange 上报）。
      const [cur, setCur] = React.useState(null)
      // 跳转指令：n 变化让目标视图重新打开详情。
      const [jumpTarget, setJumpTarget] = React.useState(null)
      const jumpSeq = React.useState(() => ({ n: 0 }))[0]
      const pushAndJump = React.useCallback((kind, id, file) => {
        setNavStack(s => [...s, { seg: seg, cur: cur }])
        setJumpTarget({ kind: kind, id: id, file: file, n: ++jumpSeq.n })
        setSeg(kind === 'case' ? 'cases' : 'refs')
      }, [seg, cur, jumpSeq])
      const onJumpRef = React.useCallback((refId) => { pushAndJump('ref', refId, null) }, [pushAndJump])
      const onJumpCase = React.useCallback((caseId) => { pushAndJump('case', caseId, null) }, [pushAndJump])
      const onJumpBack = React.useCallback(() => {
        setNavStack(s => {
          if (!s.length) return s
          const prev = s[s.length - 1]
          setJumpTarget({ kind: prev.cur ? prev.cur.kind : (prev.seg === 'cases' ? 'case' : 'ref'),
            id: prev.cur ? prev.cur.id : null, file: prev.cur ? prev.cur.file : null, n: ++jumpSeq.n })
          setSeg(prev.seg)
          return s.slice(0, -1)
        })
      }, [jumpSeq])
      const onDetailChange = React.useCallback((d) => { setCur(d) }, [])
      // 分段计数懒取：第一次切到对应分段才问 host，切分段不连发两条 RPC。
      React.useEffect(() => {
        const sid = props && props.sessionId ? String(props.sessionId) : null
        if (seg === 'cases' && count === null) {
          host.call('ascend-kb-entries-list', { sessionId: sid, page: 1 })
            .then((payload) => { if (payload && payload.ok === true) setCount(payload.count) })
            .catch(() => { /* 总数拿不到就不显示，分段文字照常 */ })
        }
        if (seg === 'refs' && refCount === null) {
          host.call('ascend-ref-list', { sessionId: sid, page: 1 })
            .then((payload) => { if (payload && payload.ok === true) setRefCount(payload.count) })
            .catch(() => { /* 同上 */ })
        }
      }, [seg, count, refCount, props])
      return React.createElement('div', null,
        React.createElement('div', { className: 'sleu-kb-seg', role: 'tablist', 'aria-label': '知识库分段' },
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'sync' ? 'true' : 'false',
            'data-on': seg === 'sync' ? '1' : '0', onClick: () => setSeg('sync') }, '同步设置'),
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'cases' ? 'true' : 'false',
            'data-on': seg === 'cases' ? '1' : '0', onClick: () => setSeg('cases') },
            '案例', count !== null ? React.createElement('span', { className: 'sleu-kb-seg-count' }, count) : null),
          React.createElement('button', { type: 'button', role: 'tab', 'aria-selected': seg === 'refs' ? 'true' : 'false',
            'data-on': seg === 'refs' ? '1' : '0', onClick: () => setSeg('refs') },
            '先验知识', refCount !== null ? React.createElement('span', { className: 'sleu-kb-seg-count' }, refCount) : null)),
        seg === 'sync'
          ? React.createElement(KnowledgeView, props)
          : (seg === 'cases'
            ? React.createElement(KbEntriesView, Object.assign({}, props, {
              jumpTarget: jumpTarget && jumpTarget.kind === 'case' ? jumpTarget : null,
              jumpDepth: navStack.length, onJumpBack: onJumpBack,
              onJumpRef: onJumpRef, onDetailChange: onDetailChange,
            }))
            : React.createElement(KbRefEntriesView, Object.assign({}, props, {
              jumpTarget: jumpTarget && jumpTarget.kind === 'ref' ? jumpTarget : null,
              jumpDepth: navStack.length, onJumpBack: onJumpBack,
              onJumpRef: onJumpRef, onJumpCase: onJumpCase, onDetailChange: onDetailChange,
            }))))
    }

    SLEUTH_VIEWS.knowledge = (props) => React.createElement(KbKnowledgeView, props)

    function ConsolePage(props) {
      const requested = props && VIEWS.some(item => item.id === props.view) ? props.view : VIEWS[0].id
      const [active, setActive] = React.useState(requested)
      const view = SLEUTH_VIEWS[active]
      return React.createElement('div', { className: 'sleu-console' },
        React.createElement('div', { className: 'sleu-console-inner' },
          React.createElement('div', { className: 'sleu-console-head' },
            React.createElement('div', null,
              React.createElement('div', { className: 'sleu-console-title' }, PANEL_LABEL),
              React.createElement('div', { className: 'sleu-console-sub' }, '知识库同步 · 全库读数与判据判决 · 自演进 · 自动收尾'),
            ),
          ),
          React.createElement('div', { className: 'sleu-console-tabs', role: 'tablist' },
            VIEWS.map(item => React.createElement('button', {
              key: item.id,
              type: 'button',
              role: 'tab',
              'aria-selected': active === item.id ? 'true' : 'false',
              'data-on': active === item.id ? '1' : '0',
              className: 'sleu-console-tab',
              onClick: () => setActive(item.id),
            }, item.label)),
          ),
          React.createElement('div', { className: 'sleu-console-body' },
            view
              ? React.createElement(view, { sessionId: props && props.sessionId })
              : React.createElement('div', { className: 'sleu-console-empty' },
                '这个子页没接上：面板源码没登记视图（重装常驻包或重启 DSH Desktop）。'),
          ),
        ),
      )
    }

    const disposers = []
    disposers.push(slots.inject('main', () => slots.register({
      name: 'main',
      key: PANEL_ID,
    }, ConsolePage)))
    disposers.push(slots.inject('sidebar.panellist', () => slots.register({
      name: 'sidebar.panellist',
      id: PANEL_ID,
      order: 30,
      label: PANEL_LABEL,
    }, ConsoleIcon)))

    if (cssDisposer !== undefined && cssDisposer !== null) disposers.push(cssDisposer)

    return () => {
      for (const dispose of disposers) {
        try {
          if (typeof dispose === 'function') dispose()
        } catch (e) { /* 一个卸载失败不阻塞其余 */ }
      }
    }
  },
}
