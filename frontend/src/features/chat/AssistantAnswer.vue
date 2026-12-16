<script setup lang="ts">
import { computed } from 'vue'
import { toAssistantBlocks } from './assistant-blocks'

const props = defineProps<{ content: string }>()
const blocks = computed(() => toAssistantBlocks(props.content))
</script>

<template>
  <section class="answer-card assistant-answer">
    <template v-for="(block, index) in blocks" :key="index">
      <h3 v-if="block.kind === 'heading'">{{ block.text }}</h3>
      <div v-else-if="block.kind === 'table'" class="assistant-answer__table" role="region" aria-label="回答中的资料表格" tabindex="0">
        <table>
          <thead><tr><th v-for="(header, column) in block.headers" :key="column" scope="col">{{ header }}</th></tr></thead>
          <tbody><tr v-for="(row, rowIndex) in block.rows" :key="rowIndex"><td v-for="(cell, column) in row" :key="column">{{ cell }}</td></tr></tbody>
        </table>
      </div>
      <p v-else>{{ block.text }}</p>
    </template>
  </section>
</template>

<style scoped>
.assistant-answer > * + * { margin-top: 14px; }
.assistant-answer h3 { margin-bottom: 0; font-size: 1.08em; line-height: 1.6; }
.assistant-answer h3:first-child { margin-top: 0; }
.assistant-answer__table { max-width: 100%; overflow-x: auto; border: 1px solid rgba(121, 89, 57, .22); border-radius: 6px; }
.assistant-answer table { width: 100%; border-collapse: collapse; text-align: left; font: inherit; }
.assistant-answer th, .assistant-answer td { min-width: 100px; padding: 10px 12px; vertical-align: top; border-bottom: 1px solid rgba(121, 89, 57, .16); }
.assistant-answer th { background: rgba(182, 128, 83, .1); font-weight: 600; }
.assistant-answer th + th, .assistant-answer td + td { border-left: 1px solid rgba(121, 89, 57, .16); }
.assistant-answer tr:last-child td { border-bottom: 0; }
</style>
