<template>
  <div class="employees-view anim-up">
    <div class="header">
      <div class="header-title-box">
        <h1 class="title">{{ $t('employees.title') }}</h1>
        <span class="badge badge-hours" v-if="totalCount > 0">{{ totalCount }} nhân viên</span>
      </div>
      
      <div class="header-actions">
        <!-- Group 1: Sync & Export -->
        <div class="action-group">
          <input type="file" accept=".xlsx,.xls" hidden ref="fileInput" @change="handleFileSelect" />
          
          <button class="btn btn-primary" @click="$refs.fileInput.click()" :disabled="syncStatus.is_running">
            <UploadCloud :size="15" />
            <span>{{ syncStatus.is_running ? $t('employees.syncing') : $t('employees.upload_sync') }}</span>
          </button>

          <button class="btn btn-purple" @click="handleMachineSyncOnly" :disabled="syncStatus.is_running">
            <RotateCw :size="15" :class="{ 'spin-anim': syncStatus.is_running }" />
            <span>{{ syncStatus.is_running ? $t('employees.syncing') : $t('employees.sync_machines_only') }}</span>
          </button>

          <a :href="exportUrl" class="btn btn-secondary">
            <FileSpreadsheet :size="15" />
            <span>{{ $t('employees.export_excel') }}</span>
          </a>
        </div>

        <!-- Group 2: Hardware Ops -->
        <div class="action-group">
          <button class="btn btn-secondary" @click="isBulkDeleteModalOpen = true">
            <Trash2 :size="15" />
            <span>{{ $t('employees.bulk_hardware_delete.title') }}</span>
          </button>
          <button class="btn btn-green" @click="isBulkPushModalOpen = true">
            <HardDriveUpload :size="15" />
            <span>{{ $t('employees.bulk_hardware_push.title') }}</span>
          </button>
        </div>

        <!-- Group 3: Printing Cards -->
        <div class="action-group">
          <button class="btn btn-purple" @click="isPrintModalOpen = true">
            <Printer :size="15" />
            <span>{{ $t('employees.card_print.button_title') }}</span>
          </button>
        </div>

        <!-- Bulk Delete (Selected) -->
        <transition name="fade">
          <button v-if="selectedIds.length > 0" class="btn btn-danger" @click="handleBulkDeleteGlobal" :disabled="bulkActionStatus.is_running">
            <Trash2 :size="15" />
            <span>{{ $t('employees.bulk_delete_all', { count: selectedIds.length }) }}</span>
          </button>
        </transition>
      </div>
    </div>
    
    <div v-if="bulkActionStatus.is_running" class="status-banner delete-banner anim-up">
      <div class="banner-content">
        <div class="spinner-sm"></div>
        <span>
          {{ $t('employees.bulk_delete_progress', { current: bulkActionStatus.processed_count + 1, total: bulkActionStatus.total_machines, ip: bulkActionStatus.current_ip }) }}
        </span>
      </div>
    </div>

    <!-- Inline Progress Banner -->
    <div v-if="syncStatus.is_running || syncStatus.progress > 0" class="status-banner anim-up" :class="{ 'status-success': syncStatus.progress === 100 && !syncStatus.is_running, 'sync-banner': syncStatus.is_running }">
      <div class="banner-content">
        <div class="spinner-sm" v-if="syncStatus.is_running"></div>
        <span v-if="syncStatus.is_running">
          {{ $t('sync.syncing') }}: <strong>{{ syncStatus.current_step }}</strong> ({{ syncStatus.progress }}%)
        </span>
        <span v-else-if="syncStatus.error" class="text-danger">
          {{ $t('common.error') }}: {{ syncStatus.error }}
        </span>
        <span v-else>
          {{ $t('employees.sync_complete', { excel: syncStatus.excel_count, machine: syncStatus.machine_only_count }) }}
        </span>
      </div>
    </div>

    <div class="filter-bar card glow">
      <div class="search-input-box">
        <Search :size="15" class="search-icon" />
        <EmployeeSearchControl v-model="searchQuery" v-model:mode="searchMode"
          :placeholder="$t('employees.search_placeholder')"
          @draft="scheduleSearch" @apply="applySearch" @composition-start="cancelSearch" />
      </div>
      <div class="select-box">
        <Filter :size="14" class="filter-icon" />
        <select v-model="statusFilter" @change="applySearch">
          <option value="">{{ $t('attendance.filters.all_status') }}</option>
          <option value="excel_synced">{{ $t('attendance.filters.status_excel') }}</option>
          <option value="machine_only">{{ $t('attendance.filters.status_machine') }}</option>
          <option value="log_only">{{ $t('attendance.filters.status_log') }}</option>
        </select>
      </div>
    </div>



    <EmployeesTable 
      :employees="employees" 
      :idSortOrder="idSortOrder"
      @sort="handleSort"
      @selection-change="handleSelectionChange"
      @view="onView"
      @edit="onEdit" 
      @delete="onDelete" 
      @coverage="onCoverage" 
    />

    <PaginationBar
      :currentPage="currentPage"
      :totalPages="totalPages"
      :totalCount="totalCount"
      @change="onPageChange"
    />

    <EditEmployeeModal 
      :isOpen="isEditModalOpen"
      :employee="selectedEmployee"
      @close="isEditModalOpen = false"
      @saved="fetchEmployees"
    />

    <BiometricCoverageModal 
      :isOpen="isCoverageModalOpen"
      :employeeId="selectedEmployee?.employee_id"
      @close="isCoverageModalOpen = false"
    />

    <EmployeeDetailsModal
      :isOpen="isDetailsModalOpen"
      :employee="selectedEmployee"
      @close="isDetailsModalOpen = false"
    />

    <BulkDeleteHardwareModal
      :isOpen="isBulkDeleteModalOpen"
      @close="isBulkDeleteModalOpen = false"
      @completed="fetchEmployees"
    />

    <BulkPushHardwareModal
      :isOpen="isBulkPushModalOpen"
      @close="isBulkPushModalOpen = false"
    />

    <PrintCardsModal
      :isOpen="isPrintModalOpen"
      :selectedEmployeeIds="selectedIds"
      @close="isPrintModalOpen = false"
    />

  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted, computed } from 'vue'
import { 
  UploadCloud, 
  RotateCw, 
  FileSpreadsheet, 
  Trash2, 
  HardDriveUpload, 
  Printer, 
  Search, 
  Filter 
} from 'lucide-vue-next'
import { employeesApi } from './api'
import EmployeesTable from './components/EmployeesTable.vue'
import EditEmployeeModal from './components/EditEmployeeModal.vue'
import EmployeeDetailsModal from './components/EmployeeDetailsModal.vue'
import BiometricCoverageModal from './components/BiometricCoverageModal.vue'
import BulkDeleteHardwareModal from './components/BulkDeleteHardwareModal.vue'
import BulkPushHardwareModal from './components/BulkPushHardwareModal.vue'
import PrintCardsModal from './components/PrintCardsModal.vue'
import PaginationBar from '@/components/shared/PaginationBar.vue'
import EmployeeSearchControl from '@/components/shared/EmployeeSearchControl.vue'
import { useDebouncedApply } from '@/composables/useDebouncedApply'
import { dailySummaryApi } from '@/features/daily_summary/api'
import { useI18n } from 'vue-i18n'
import { useNotificationStore } from '@/stores/notification.js'

const { t } = useI18n()
const notification = useNotificationStore()

const employees = ref([])
const searchQuery = ref('')
const searchMode = ref('contains')
const statusFilter = ref('')
const appliedFilters = ref({})

const currentPage = ref(1)
const totalCount = ref(0)
const totalPages = ref(0)
const idSortOrder = ref('asc')
const PAGE_SIZE = 50

const selectedIds = ref([])
const isPrintModalOpen = ref(false)
const bulkActionStatus = ref({
  is_running: false,
  total_machines: 0,
  processed_count: 0,
  current_ip: '',
  error: null
})


const fileInput = ref(null)

const exportUrl = computed(() => {
  const params = new URLSearchParams(appliedFilters.value)
  return `/api/employees/export?${params.toString()}`
})

import { bulkDeleteGlobal, getBulkDeleteStatus } from '@/features/machines/api'

const handleSelectionChange = (ids) => {
  selectedIds.value = ids
}

let bulkPollInterval = null

const handleBulkDeleteGlobal = async () => {
  if (selectedIds.value.length === 0) return
  
  const confirmed = await notification.confirm(
    t('employees.delete_bulk_global_confirm', { count: selectedIds.value.length }),
    t('actions.confirm')
  )
  if (!confirmed) return

  try {
    const res = await bulkDeleteGlobal(selectedIds.value)
    bulkActionStatus.value.is_running = true
    bulkActionStatus.value.error = null
    startBulkPolling()
  } catch (err) {
    notification.error(t('common.error') + ': ' + err.message)
  }
}

const startBulkPolling = () => {
  if (bulkPollInterval) clearInterval(bulkPollInterval)
  bulkPollInterval = setInterval(async () => {
    try {
      const data = await getBulkDeleteStatus()
      bulkActionStatus.value = {
        is_running: data.is_running,
        total_machines: data.total_machines,
        processed_count: data.processed_count,
        current_ip: data.current_ip,
        error: data.results?.[data.current_ip]?.status === 'Error' ? data.results[data.current_ip].message : null
      }
      
      if (!data.is_running) {
        clearInterval(bulkPollInterval)
        selectedIds.value = []
        fetchEmployees()
      }
    } catch (e) {
      console.error('Bulk polling error', e)
    }
  }, 1000)
}

const syncStatus = ref({
  is_running: false,
  progress: 0,
  current_step: '',
  excel_count: 0,
  machine_only_count: 0,
  error: null
})

let syncPollInterval = null

const handleFileSelect = async (e) => {
  const file = e.target.files[0]
  if (!file) return
  
  try {
    syncStatus.value.is_running = true
    syncStatus.value.progress = 0
    syncStatus.value.current_step = t('sync.uploading')
    syncStatus.value.error = null
    
    await dailySummaryApi.syncExcel(file)
    startSyncPolling()
  } catch (err) {
    syncStatus.value.is_running = false
    syncStatus.value.error = err.response?.data?.detail || t('common.error')
  } finally {
    e.target.value = '' // reset
  }
}

const handleMachineSyncOnly = async () => {
  try {
    syncStatus.value.is_running = true
    syncStatus.value.progress = 0
    syncStatus.value.current_step = t('sync.initiating')
    syncStatus.value.error = null
    
    await dailySummaryApi.syncExcel(null)
    startSyncPolling()
  } catch (err) {
    syncStatus.value.is_running = false
    syncStatus.value.error = err.response?.data?.detail || t('common.error')
  }
}

const startSyncPolling = () => {
  if (syncPollInterval) clearInterval(syncPollInterval)
  syncPollInterval = setInterval(async () => {
    try {
      const { data } = await dailySummaryApi.getSyncStatus()
      syncStatus.value = data
      
      if (!data.is_running && data.progress === 100) {
        clearInterval(syncPollInterval)
        fetchEmployees()
      } else if (data.error) {
        clearInterval(syncPollInterval)
      }
    } catch (e) {
      console.error('Polling error', e)
    }
  }, 1000)
}

let employeeRequest = null
const fetchEmployees = async () => {
  employeeRequest?.abort()
  const controller = new AbortController()
  employeeRequest = controller
  try {
    const filters = { ...appliedFilters.value, order: idSortOrder.value }
    const result = await employeesApi.getEmployees(filters, currentPage.value, PAGE_SIZE, controller.signal)
    if (employeeRequest !== controller || controller.signal.aborted) return
    employees.value = result.items
    totalCount.value = result.total_count
    totalPages.value = result.total_pages
  } catch (err) {
    if (!controller.signal.aborted) console.error('Failed to fetch employees:', err)
  } finally {
    if (employeeRequest === controller) employeeRequest = null
  }
}

const onPageChange = (page) => {
  currentPage.value = page
  fetchEmployees()
}

const resetAndFetch = () => {
  currentPage.value = 1
  fetchEmployees()
}

const { applyNow: applySearch, schedule: scheduleSearch, cancel: cancelSearch } = useDebouncedApply(() => {
  const term = searchQuery.value.trim()
  appliedFilters.value = {
    ...(term && { search: term, search_mode: searchMode.value }),
    ...(statusFilter.value && { source_status: statusFilter.value }),
  }
  resetAndFetch()
})

const handleSort = (key) => {
  if (key === 'id') {
    idSortOrder.value = idSortOrder.value === 'asc' ? 'desc' : 'asc'
    resetAndFetch()
  }
}



const isEditModalOpen = ref(false)
const isDetailsModalOpen = ref(false)
const isCoverageModalOpen = ref(false)
const isBulkDeleteModalOpen = ref(false)
const isBulkPushModalOpen = ref(false)
const selectedEmployee = ref(null)

const onView = (emp) => {
  selectedEmployee.value = emp
  isDetailsModalOpen.value = true
}

const onEdit = (emp) => {
  selectedEmployee.value = emp
  isEditModalOpen.value = true
}

const onDelete = async (emp) => {
  const name = emp.emp_name || emp.employee_id
  const confirmed = await notification.confirm(
    t('employees.delete_hardware_confirm', { name }),
    t('actions.confirm')
  )
  if (confirmed) {
    try {
      const result = await employeesApi.deleteEmployee(emp.employee_id)
      if (result.log_only) {
        notification.success(t('employees.delete_log_only', { id: emp.employee_id }))
      } else {
        notification.warn(t('employees.delete_not_verified', { id: emp.employee_id }))
      }
      fetchEmployees()
    } catch (err) {
      notification.error(t('common.error'))
    }
  }
}

const onCoverage = async (emp) => {
  selectedEmployee.value = emp
  isCoverageModalOpen.value = true
}

onMounted(() => {
  fetchEmployees()
  
  // Resume polling if it was running
  dailySummaryApi.getSyncStatus().then(({ data }) => {
    if (data.is_running) {
      syncStatus.value = data
      startSyncPolling()
    }
  }).catch(e => console.error(e))
})

onUnmounted(() => {
  if (syncPollInterval) clearInterval(syncPollInterval)
  employeeRequest?.abort()
})
</script>

<style scoped>
.employees-view {
  color: #e2e8f0;
  width: 100%;
}

.header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
  flex-wrap: wrap;
  gap: 16px;
}

.header-title-box {
  display: flex;
  align-items: center;
  gap: 12px;
}

.header h1 {
  font-size: 1.7rem;
  font-weight: 800;
  color: #ffffff;
  margin: 0;
  letter-spacing: -0.02em;
}

.btn-primary {
  background-color: #3b82f6;
  color: white;
  border: none;
  padding: 10px 20px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: 600;
  transition: background-color 0.2s;
}

.btn-primary:hover {
  background-color: #2563eb;
}

.btn-primary:disabled {
  background-color: #475569;
  cursor: not-allowed;
}

.btn-secondary {
  background-color: #475569;
  color: white;
  border: none;
  padding: 10px 20px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: 600;
  transition: background-color 0.2s;
  display: flex;
  align-items: center;
  gap: 8px;
  text-decoration: none;
}

.btn-secondary:hover:not(:disabled) {
  background-color: #64748b;
}


.btn-outline-danger {
  border-color: #ef4444 !important;
  color: #ef4444 !important;
}
.btn-outline-danger:hover:not(:disabled) {
  background-color: rgba(239, 68, 68, 0.1) !important;
}

.header-actions {
  display: flex;
  flex-direction: column;
  gap: 12px;
  align-items: flex-end;
}

.action-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.btn-danger {
  background-color: #dc2626;
  color: white;
  border: none;
  padding: 10px 20px;
  border-radius: 6px;
  cursor: pointer;
  font-weight: 600;
  transition: all 0.2s;
  display: flex;
  align-items: center;
  gap: 8px;
}

.btn-danger:hover {
  background-color: #b91c1c;
  box-shadow: 0 4px 12px rgba(220, 38, 38, 0.3);
}

.btn-danger:disabled {
  background-color: #7f1d1d;
  opacity: 0.6;
  cursor: not-allowed;
}

.status-banner {
  background-color: #334155;
  padding: 12px 20px;
  border-radius: 6px;
  margin-bottom: 24px;
  border-left: 4px solid #3b82f6;
}

.bulk-banner {
  border-left-color: #f87171;
  background-color: rgba(239, 68, 68, 0.05);
}

.status-success {
  border-left-color: #22c55e;
  background-color: #0f172a;
}

.banner-content {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: 0.95rem;
}

.spinner-small {
  width: 16px;
  height: 16px;
  border: 2px solid rgba(255, 255, 255, 0.2);
  border-top: 2px solid #fff;
  border-radius: 50%;
  animation: rotate 1s linear infinite;
}

@keyframes rotate {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

.text-danger {
  color: #ef4444;
}

.animate-in {
  animation: slideDown 0.4s ease-out forwards;
}

@keyframes slideDown {
  from { opacity: 0; transform: translateY(-10px); }
  to { opacity: 1; transform: translateY(0); }
}

.filter-bar {
  display: flex;
  gap: 16px;
  margin-bottom: 20px;
  padding: 14px 18px;
  border-radius: var(--radius-lg);
  align-items: center;
  flex-wrap: wrap;
}

.search-input-box {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 240px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0 14px;
}
.search-input-box:focus-within {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.25);
}
.search-icon {
  color: var(--cyan);
}

.select-box {
  display: flex;
  align-items: center;
  gap: 8px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 0 12px;
}
.filter-icon {
  color: var(--text-dim);
}
.select-box select {
  background: transparent;
  border: none;
  padding: 9px 0;
  cursor: pointer;
  width: auto;
}
</style>
<style scoped>
.spin {
  animation: spin 1.5s linear infinite;
  display: inline-block;
}
.clear-dropdown {
  position: absolute;
  top: 100%;
  left: 0;
  margin-top: 4px;
  background: rgba(15, 23, 42, 0.98);
  border: 1px solid rgba(239, 68, 68, 0.3);
  border-radius: 12px;
  padding: 0.5rem;
  z-index: 100;
  min-width: 200px;
  backdrop-filter: blur(12px);
  box-shadow: 0 10px 25px rgba(0,0,0,0.5);
}
.clear-dropdown-header {
  font-size: 0.75rem;
  color: #94a3b8;
  padding: 0.25rem 0.5rem;
  margin-bottom: 0.25rem;
}
.clear-dropdown-item {
  display: block;
  width: 100%;
  text-align: left;
  padding: 0.5rem 0.75rem;
  background: transparent;
  border: none;
  color: #e2e8f0;
  border-radius: 8px;
  cursor: pointer;
  font-size: 0.85rem;
  transition: background 0.15s;
}
.clear-dropdown-item:hover {
  background: rgba(239, 68, 68, 0.15);
  color: #ef4444;
}
.clear-dropdown-item:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
