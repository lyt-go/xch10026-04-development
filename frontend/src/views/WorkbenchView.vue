<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
        <button v-if="showCrossFeatures" class="btn accent" data-testid="cross-chain" type="button" @click="loadCrossSummary">
          跨模块链路
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <!-- 钻孔进度看板 (borehole_record 专属) -->
    <div v-if="meta.key === 'borehole_record'" class="dashboard-section">
      <h3>钻孔进度看板</h3>
      <div class="progress-board">
        <div v-for="(bh, idx) in boreholeProgress" :key="idx" class="progress-bar-row">
          <span class="bh-label">{{ bh.id }}</span>
          <div class="progress-track">
            <div class="progress-fill" :style="{ width: bh.pct + '%', backgroundColor: bh.color }"></div>
          </div>
          <span class="bh-status">{{ bh.status }}</span>
          <span class="bh-depth">{{ bh.depth }}m</span>
        </div>
      </div>
    </div>

    <!-- 地层可视化 (stratum_layer 专属) -->
    <div v-if="meta.key === 'stratum_layer'" class="dashboard-section">
      <h3>地层柱状可视化</h3>
      <div class="stratum-viz">
        <div v-for="(layer, idx) in stratumVisualData" :key="idx" class="stratum-bar"
             :style="{ height: layer.height + 'px', backgroundColor: layer.color }">
          <span class="stratum-name">{{ layer.name }}</span>
          <span class="stratum-depth">{{ layer.depth }}m</span>
        </div>
      </div>
    </div>

    <!-- 试验数据联动 (lab_test 专属) -->
    <div v-if="meta.key === 'lab_test'" class="dashboard-section">
      <h3>试验数据联动</h3>
      <div class="test-linkage">
        <div v-for="(test, idx) in testLinkageData" :key="idx" class="linkage-card">
          <div class="linkage-header">
            <strong>{{ test.id }}</strong>
            <span :class="'badge ' + test.statusClass">{{ test.status }}</span>
          </div>
          <div class="linkage-body">
            <span>样品: {{ test.sampleId }}</span>
            <span>项目: {{ test.project }}</span>
            <span v-if="test.result">结果: {{ test.result }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 跨模块链路摘要面板 -->
    <div v-if="crossSummary" class="dashboard-section cross-chain-panel">
      <h3>跨模块链路摘要</h3>
      <div class="chain-stats">
        <span class="chain-item">链路深度: {{ crossSummary.chain_depth }}</span>
        <span class="chain-item" :class="{ broken: !crossSummary.chain_valid }">
          {{ crossSummary.chain_valid ? '链路完整' : '链路断裂: ' + crossSummary.broken_at }}
        </span>
        <span class="chain-item">子记录: {{ crossSummary.children_count }}</span>
      </div>
      <div v-if="crossSummary.children_summary" class="children-list">
        <span v-for="(cnt, module) in crossSummary.children_summary" :key="module" class="child-tag">
          {{ module }}: {{ cnt }}
        </span>
      </div>
    </div>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)"
            @click="rowClick(row)" class="clickable-row">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>
            <span :class="statusBadge(String(row.status))">{{ row.status }}</span>
            <span v-if="row.abnormal" class="abnormal-dot" title="异常标记">!</span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click.stop="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <!-- 记录详情/联动弹窗 -->
    <div v-if="selectedRow" class="modal-backdrop" data-testid="detail-modal">
      <div class="modal wide-modal">
        <h3>{{ meta.entity }}详情 — {{ selectedRow[meta.fields[0]] }}</h3>
        <div class="detail-grid">
          <div v-for="field in meta.fields" :key="field" class="detail-field">
            <label>{{ field }}</label>
            <span>{{ selectedRow[field] || '—' }}</span>
          </div>
        </div>

        <!-- 钻孔详情：分层覆盖核验 + 终孔回执 + 已收料交接 -->
        <div v-if="boreholeDetail && !boreholeDetail.error" class="finalization-panel">
          <h4>分层覆盖核验（孔口到孔底）</h4>
          <p class="coverage-line" :class="{ bad: !boreholeDetail.finalization.coverage.covered }">
            {{ boreholeDetail.finalization.coverage.covered ? '已复核层段连续覆盖孔底' : '未连续覆盖：' + boreholeDetail.finalization.coverage.message }}
            · 孔底 {{ boreholeDetail.finalization.coverage.target_depth }} 米
          </p>
          <div class="coverage-strip">
            <div v-for="seg in boreholeDetail.finalization.coverage.reviewed_segments" :key="seg.层序编号"
                 class="coverage-seg">
              {{ seg.层序编号 }}：{{ seg.层顶深度 }}–{{ seg.层底深度 }} 米（{{ seg.岩土名称 }}）
            </div>
            <div v-for="gap in boreholeDetail.finalization.coverage.reviewed_gaps" :key="'gap'+gap.from"
                 class="coverage-seg gap">
              缺段 {{ gap.from }}–{{ gap.to }} 米
            </div>
            <div v-for="p in boreholeDetail.finalization.coverage.pending_ranges" :key="'p'+p.层序编号"
                 class="coverage-seg pending">
              待复核 {{ p.from }}–{{ p.to }} 米（{{ p.层序编号 }}）
            </div>
          </div>

          <h4>终孔回执</h4>
          <div v-if="boreholeDetail.finalization.receipt" class="receipt-block">
            <p>
              回执 {{ boreholeDetail.finalization.receipt.终孔回执号 }}
              · 分层版 {{ boreholeDetail.finalization.receipt.采用分层版 }}
              · 孔底 {{ boreholeDetail.finalization.receipt.孔底深度 }} 米
              · 层界 {{ boreholeDetail.finalization.receipt.层界 }}
            </p>
            <div class="segment-list">
              <span v-for="seg in boreholeDetail.finalization.receipt.层段" :key="seg.层序编号" class="segment-chip">
                {{ seg.层序编号 }} {{ seg.层顶深度 }}–{{ seg.层底深度 }} 米
              </span>
            </div>
          </div>
          <p v-else class="empty-hint">尚未出具终孔回执</p>

          <h4>封孔交接（从钻孔详情重开）</h4>
          <div v-if="boreholeDetail.finalization.handovers.length" class="handover-list">
            <button v-for="item in boreholeDetail.finalization.handovers" :key="item.id"
                    class="link" type="button" @click="reopenHandover(item.id)">
              {{ item.交接号 }} · {{ item.接收状态 }} · 实收层界 {{ item.实收层界 }} · 孔底 {{ item.实收孔底深度 }} 米
            </button>
          </div>
          <p v-else class="empty-hint">暂无封孔交接</p>

          <div v-if="handoverDetail" class="handover-detail">
            <h4>交接 {{ handoverDetail.handover.交接号 }}</h4>
            <p>
              实收分层版 {{ handoverDetail.handover.采用分层版 }}
              · 实收层界 {{ handoverDetail.handover.实收层界 }}
              · 实收孔底 {{ handoverDetail.handover.实收孔底深度 }} 米
              · 签收人 {{ handoverDetail.handover.签收人 || '—' }}
            </p>
            <div class="segment-list">
              <span v-for="seg in handoverDetail.handover.实收层段" :key="seg.层序编号" class="segment-chip">
                {{ seg.层序编号 }} {{ seg.层顶深度 }}–{{ seg.层底深度 }} 米
              </span>
            </div>
            <div v-if="handoverDetail.current_differences.length" class="diff-list">
              <p v-for="(diff, idx) in handoverDetail.current_differences" :key="idx" class="diff-line">
                {{ diff.层序编号 }}：登记 {{ diff.登记层底 }} / 当前 {{ diff.当前层底 }}（{{ diff.说明 }}）
              </p>
            </div>
            <p v-else class="empty-hint">交接登记与当前分层一致</p>
            <button
              v-if="handoverDetail.handover.接收状态 === '已发料'"
              class="btn"
              type="button"
              @click="openRedispatchDialog(handoverDetail.handover.id)"
            >
              按核准后的更正重新发料
            </button>
          </div>
        </div>

        <!-- 封孔交接详情：直接从列表打开 -->
        <div v-if="handoverDetail && meta.key === 'sealing_handover'" class="finalization-panel">
          <h4>实收与回执核对</h4>
          <p>
            回执 {{ handoverDetail.handover.终孔回执号 }}
            · 采用分层版 {{ handoverDetail.handover.采用分层版 }}
            · 实收层界 {{ handoverDetail.handover.实收层界 }}
            · 实收孔底 {{ handoverDetail.handover.实收孔底深度 }} 米
            · 签收人 {{ handoverDetail.handover.签收人 || '—' }}
          </p>
          <div class="segment-list">
            <span v-for="seg in handoverDetail.handover.实收层段" :key="seg.层序编号" class="segment-chip">
              {{ seg.层序编号 }} {{ seg.层顶深度 }}–{{ seg.层底深度 }} 米
            </span>
          </div>
          <p v-for="(diff, idx) in handoverDetail.current_differences" :key="idx" class="diff-line">
            后续更正差异 — {{ diff.层序编号 }}：登记 {{ diff.登记层底 }} / 当前 {{ diff.当前层底 }}
          </p>
        </div>

        <div v-if="rowCrossChain" class="detail-chain">
          <h4>数据链路追溯</h4>
          <div class="chain-path">
            <span v-for="(node, idx) in rowCrossChain.chain" :key="idx" class="chain-node">
              {{ node.module }}
              <span v-if="idx < rowCrossChain.chain.length - 1" class="chain-arrow">&rarr;</span>
            </span>
          </div>
        </div>
        <button class="btn" type="button" @click="closeDetail">关闭</button>
      </div>
    </div>

    <!-- 动作参数弹窗 -->
    <div v-if="actionDialog" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="confirmActionDialog">
        <h3>{{ actionDialog.action }} — {{ actionDialog.row[meta.fields[0]] }}</h3>
        <label v-for="input in actionInputs" :key="input.field" class="create-field">
          <span>{{ input.label }}</span>
          <input v-model="actionDialogValues[input.field]" :data-testid="`action-input-${input.field}`" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionDialog = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit">执行</button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { toRef } from 'vue'
import { useWorkbench } from '@/composables/useWorkbench'

const props = defineProps<{ moduleKey: string }>()
const moduleKeyRef = toRef(props, 'moduleKey')

const {
  meta, rows, total, errorMessage, filters, filterFields,
  showCreate, creating, createValues, showCrossFeatures,
  crossSummary, selectedRow, rowCrossChain,
  boreholeDetail, handoverDetail,
  actionDialog, actionDialogValues, actionInputs,
  stats, statusSummary, boreholeProgress, stratumVisualData,
  testLinkageData, statusBadge,
  resetFilters, exportRows, openCreate, submitCreate,
  runAction, confirmActionDialog, loadCrossSummary, rowClick,
  closeDetail, reopenHandover, openRedispatchDialog, reload,
} = useWorkbench(moduleKeyRef)
</script>

<style scoped>
.dashboard-section {
  margin: 12px 0;
  padding: 12px 16px;
  background: var(--card-bg, #f8fafc);
  border: 1px solid var(--border-color, #e2e8f0);
  border-radius: 8px;
}
.progress-board { display: flex; flex-direction: column; gap: 8px; }
.progress-bar-row { display: flex; align-items: center; gap: 10px; }
.bh-label { min-width: 90px; font-weight: 600; font-size: 13px; }
.progress-track { flex: 1; height: 10px; background: #e5e7eb; border-radius: 5px; overflow: hidden; }
.progress-fill { height: 100%; border-radius: 5px; transition: width 0.4s; }
.bh-status { min-width: 70px; font-size: 12px; color: #6b7280; }
.bh-depth { min-width: 50px; font-size: 12px; color: #374151; text-align: right; }

.stratum-viz { display: flex; flex-direction: column-reverse; border-left: 2px solid #374151; border-bottom: 2px solid #374151; min-height: 200px; padding: 0 8px; }
.stratum-bar { display: flex; flex-direction: column; justify-content: center; align-items: center; border: 1px solid rgba(0,0,0,0.15); border-radius: 3px 3px 0 0; min-width: 120px; transition: all 0.2s; }
.stratum-bar:hover { opacity: 0.85; transform: scaleX(1.05); }
.stratum-name { font-size: 12px; font-weight: 600; color: #1f2937; }
.stratum-depth { font-size: 11px; color: #4b5563; }

.test-linkage { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 8px; }
.linkage-card { padding: 10px; background: #fff; border: 1px solid #e5e7eb; border-radius: 6px; }
.linkage-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.linkage-body { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #6b7280; }
.badge { padding: 1px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; }
.badge.done { background: #dcfce7; color: #166534; }
.badge.in-progress { background: #dbeafe; color: #1e40af; }
.badge.pending { background: #fef3c7; color: #92400e; }

.cross-chain-panel { background: #f0fdf4; border-color: #bbf7d0; }
.chain-stats { display: flex; gap: 16px; flex-wrap: wrap; }
.chain-item { font-size: 13px; color: #374151; }
.chain-item.broken { color: #dc2626; font-weight: 600; }
.children-list { margin-top: 8px; display: flex; gap: 6px; flex-wrap: wrap; }
.child-tag { padding: 2px 8px; background: #dbeafe; border-radius: 10px; font-size: 11px; color: #1e40af; }

.wide-modal { max-width: 640px; }
.detail-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 12px 0; }
.detail-field { display: flex; flex-direction: column; }
.detail-field label { font-size: 11px; color: #9ca3af; }
.detail-field span { font-size: 14px; color: #1f2937; }
.detail-chain { margin: 12px 0; padding: 10px; background: #f0fdf4; border-radius: 6px; }
.chain-path { display: flex; align-items: center; flex-wrap: wrap; gap: 4px; }
.chain-node { font-size: 12px; padding: 2px 6px; background: #dbeafe; border-radius: 4px; color: #1e40af; }
.chain-arrow { color: #9ca3af; margin: 0 2px; }

.clickable-row { cursor: pointer; }
.clickable-row:hover { background: #f0fdf4; }

.abnormal-dot { display: inline-block; width: 8px; height: 8px; background: #ef4444; border-radius: 50%; margin-left: 6px; vertical-align: middle; }

.badge-pending { color: #92400e; font-weight: 600; }
.badge-active { color: #1e40af; font-weight: 600; }
.badge-progress { color: #047857; font-weight: 600; }
.badge-done { color: #6b7280; }
</style>