    // ── 读报告：宿主右侧栏优先；拿不到 sidebarRight 时退化为面板内宽视图 ─────────
    let sidebarRightService = null

    function probeSidebarRight(ctx) {
      sidebarRightService = null
      const take = (value) => {
        if (!sidebarRightService && value && typeof value.openResource === 'function') sidebarRightService = value
      }
      try { take(ctx.get('sidebarRight')) } catch { /* 未声明时可能抛 */ }
      try {
        if (typeof ctx.inject === 'function') {
          ctx.inject(['sidebarRight'], (scope) => {
            try { take(scope.get('sidebarRight')) } catch { /* 子 scope 也没有就保持 null */ }
          })
        }
      } catch { /* 注册失败就只靠前面的探针 */ }
    }

    function reportSidebarAvailable() {
      return !!sidebarRightService
    }

    function reportPathOf(row) {
      const extra = (row && row.extra) || {}
      return String(extra.reportFile || (row && row.reportFile) || '').trim()
    }

    // 会话地址：绝对路径按段编码后接在 /session/<会话号>/ 后面；报告与证据共用这一份拼法。
    function fileResourceAddress(sessionId, path) {
      const sid = String(sessionId || '')
      const text = String(path || '').replace(/\\/g, '/')
      if (!sid || !text) return ''
      const encode = (segment) => encodeURIComponent(segment).replace(/%3A/gi, ':')
      return 'dsh-resource://file/session/' + encode(sid) + '/' + text.split('/').map(encode).join('/')
    }

    function reportAddressFor(row) {
      const rel = reportPathOf(row)
      const sessionId = String(store.sessionId || (row && row.harnessSession) || '')
      if (!sessionId || !rel) return ''
      const tracesDir = store.data && store.data.tracesDir ? String(store.data.tracesDir) : ''
      const clean = rel.replace(/\\/g, '/').replace(/^(?:\.\/)+/, '')
      const tail = clean.replace(/^traces\//, '')
      const path = tracesDir
        ? tracesDir.replace(/\\/g, '/').replace(/\/+$/, '') + '/' + tail
        : clean
      return fileResourceAddress(sessionId, path)
    }

    // 证据文件在右侧栏打开：先向 Host 再确认一次路径（存在、在仓库内、类型可预览），
    // 再交给 sidebarRight；拿不到服务或任何一步不成立都返回原因，由调用方回落成复制路径。
    // 返回值：'sidebar' | 'missing' | 'outside' | 'unsupported' | 'no-sidebar' | 'failed'。
    function openEvidenceInSidebar(row, filePath, line) {
      return rpcCall('copilot-evidence', {
        cwd: store.cwd,
        tracesDir: store.data && store.data.tracesDir,
        path: filePath,
      }).then((value) => {
        // rpcCall 已经解掉外层信封，这里拿到的是 Host 返回的 value 本身。
        const detail = value || {}
        if (detail.ok !== true) return 'failed'
        if (!detail.exists) return detail.reason === 'outside' ? 'outside' : 'missing'
        if (detail.kind === 'unsupported') return 'unsupported'
        if (!sidebarRightService || typeof sidebarRightService.openResource !== 'function') return 'no-sidebar'
        const sessionId = String(store.sessionId || (row && row.harnessSession) || '')
        const address = fileResourceAddress(sessionId, detail.absPath)
        if (!address) return 'failed'
        try {
          if (line) sidebarRightService.openResource(address, { params: { line } })
          else sidebarRightService.openResource(address)
          return 'sidebar'
        } catch {
          return 'failed'
        }
      }, () => 'failed')
    }

    function openReportFallback(row) {
      const seq = store.reportViewerSeq + 1
      store.reportViewerSeq = seq
      store.reportViewer = {
        open: true, loading: true, text: '', error: '',
        path: reportPathOf(row),
      }
      emit()
      rpcCall('copilot-report', {
        cwd: store.cwd,
        tracesDir: store.data && store.data.tracesDir,
        traceSessionId: row && row.sessionId ? row.sessionId : '',
        traceFile: row && row.file ? row.file : '',
        reportFile: reportPathOf(row),
      }).then((res) => {
        if (store.reportViewerSeq !== seq) return
        if (res && res.ok) {
          store.reportViewer = Object.assign({}, store.reportViewer, { loading: false, text: String(res.text || ''), error: '' })
        } else {
          store.reportViewer = Object.assign({}, store.reportViewer, { loading: false, text: '', error: (res && res.message) || tr('report.none') })
        }
        emit()
      }, (error) => {
        if (store.reportViewerSeq !== seq) return
        store.reportViewer = Object.assign({}, store.reportViewer, { loading: false, text: '', error: String((error && error.message) || error) })
        emit()
      })
    }

    function closeReportViewer() {
      if (!store.reportViewer || !store.reportViewer.open) return
      store.reportViewerSeq += 1
      store.reportViewer = { open: false, loading: false, text: '', error: '', path: '' }
      emit()
    }

    // 返回 'sidebar' | 'viewer' | ''，调用方据此给提示。
    function openReportForRow(row) {
      if (!row) return ''
      const address = reportAddressFor(row)
      if (address && sidebarRightService && typeof sidebarRightService.openResource === 'function') {
        try {
          sidebarRightService.openResource(address)
          return 'sidebar'
        } catch {
          // 宿主接口在但打不开（例如当前没有可见的会话）→ 下面走回退宽视图。
        }
      }
      openReportFallback(row)
      return 'viewer'
    }

    // 重试由 trace-offload 的本地端点触发；它按 DSH 会话 id 找内存里的状态。
    async function retryReportForRow(row) {
      const candidates = []
      const add = (value) => {
        const id = String(value || '')
        if (id && candidates.indexOf(id) < 0) candidates.push(id)
      }
      add(store.sessionId)
      add(row && row.harnessSession)
      if (row && Array.isArray(row.resumeSessions)) row.resumeSessions.forEach(add)
      let message = ''
      for (const sessionId of candidates) {
        let res
        let data = {}
        try {
          res = await fetch('/trace-offload/api/report-retry', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ sessionId }),
          })
          data = await res.json().catch(() => ({}))
        } catch (error) {
          return { ok: false, message: String((error && error.message) || error) }
        }
        if (res && res.ok && data && data.ok) return { ok: true }
        message = (data && (data.message || data.code)) || ('HTTP ' + (res ? res.status : 'ERR'))
        if (!data || data.code !== 'E_NO_SESSION') break
      }
      return { ok: false, message: message || tr('report.retryFailed', { message: tr('none') }) }
    }
