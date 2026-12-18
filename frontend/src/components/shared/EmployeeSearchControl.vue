<template>
  <div class="employee-search-control">
    <input
      :id="inputId"
      type="text"
      :value="modelValue"
      :placeholder="placeholder"
      :aria-label="$t('employee_search.query')"
      @input="updateText"
      @compositionstart="startComposition"
      @compositionend="endComposition"
      @keydown.enter="applyOnEnter"
    />
    <select v-if="showMode" :value="mode" :aria-label="$t('employee_search.mode')" @change="changeMode">
      <option value="contains">{{ $t('employee_search.contains') }}</option>
      <option value="exact_id">{{ $t('employee_search.exact_id') }}</option>
      <option value="id_prefix">{{ $t('employee_search.id_prefix') }}</option>
    </select>
  </div>
</template>

<script setup>
defineProps({
  inputId: String,
  modelValue: { type: String, default: '' },
  mode: { type: String, default: 'contains' },
  placeholder: { type: String, default: '' },
  showMode: { type: Boolean, default: true },
})
const emit = defineEmits(['update:modelValue', 'update:mode', 'draft', 'apply', 'composition-start'])
let composing = false

function startComposition() {
  composing = true
  emit('composition-start')
}

function updateText(event) {
  if (composing || event.isComposing) return
  emit('update:modelValue', event.target.value)
  emit('draft')
}

function endComposition(event) {
  if (!composing) return
  composing = false
  updateText(event)
}

function applyOnEnter(event) {
  if (composing || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  emit('apply')
}

function changeMode(event) {
  emit('update:mode', event.target.value)
  emit('apply')
}
</script>

<style scoped>
.employee-search-control {
  display: flex;
  flex: 1;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.employee-search-control input,
.employee-search-control select {
  min-height: 38px;
  padding: 0 10px;
  border: 1px solid rgba(148, 163, 184, 0.24);
  border-radius: 8px;
  background: #0f172a;
  color: #e2e8f0;
  font: inherit;
}

.employee-search-control input {
  flex: 1 1 9rem;
  min-width: 0;
}

.employee-search-control :is(input, select):focus-visible {
  outline: 2px solid #38bdf8;
  outline-offset: 2px;
}
</style>
