import axios from 'axios'

const API_BASE = '/api/daily-summary'

export const dailySummaryApi = {
  getUniqueShifts() {
    return axios.get(`${API_BASE}/unique-shifts`)
  },
  
  getSummary(params) {
    const { signal, ...queryParams } = params
    // Strip empty strings to prevent FastAPI 422 errors
    const cleanParams = Object.fromEntries(
      Object.entries(queryParams).filter(([_, v]) => v !== '' && v !== null && v !== undefined)
    )
    return axios.get(API_BASE, { params: cleanParams, signal })
  },
  
  getDetail(employeeId, workDate, signal) {
    return axios.get(`${API_BASE}/detail`, {
      params: { employee_id: employeeId, work_date: workDate, exact_employee: true },
      signal,
    })
  },
  
  startExport(params) {
    return axios.post(`${API_BASE}/export`, null, { params })
  },
  
  getExportStatus(jobId, signal) {
    return axios.get(`${API_BASE}/export/status`, { params: { job_id: jobId }, signal })
  },
  
  downloadExport(jobId) {
    return axios.get(`${API_BASE}/export/download`, { params: { job_id: jobId }, responseType: 'blob' })
  },
  
  cancelExport(jobId) {
    return axios.post(`${API_BASE}/export/cancel`, null, { params: { job_id: jobId } })
  },
  
  syncExcel(file) {
    const formData = new FormData()
    if (file) {
      formData.append('file', file)
    }
    return axios.post(`${API_BASE}/sync-excel`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' }
    })
  },
  
  getSyncStatus() {
    return axios.get(`${API_BASE}/sync-excel/status`)
  }
}
