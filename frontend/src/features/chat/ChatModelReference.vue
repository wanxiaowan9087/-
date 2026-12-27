<script setup lang="ts">
import { computed } from 'vue'
import type { RobotProduct } from './product-catalog'
import { resolveChatModelReference } from './chat-model-reference'

const props = defineProps<{ question?: string; product?: RobotProduct }>()
const emit = defineEmits<{ select: [id: string] }>()
const model = computed(() => props.product ?? resolveChatModelReference(props.question ?? ''))
</script>

<template>
  <button v-if="model" type="button" class="chat-model-reference" :data-model-reference="model.id"
    :aria-label="'查看 ' + model.name + ' 的展厅资料'" @click="emit('select', model.id)">
    <img :src="model.image" alt="" width="48" height="40" loading="lazy" />
    <span><small>{{ product ? '本条回答的机型 · 展厅资料' : '你提到的机型 · 展厅资料' }}</small><strong>{{ model.name }}</strong></span>
    <span class="chat-model-reference__arrow" aria-hidden="true">↗</span>
  </button>
</template>

<style scoped>
.chat-model-reference {
  display: flex; gap: .65rem; align-items: center; max-width: 100%;
  margin-top: .75rem; padding: .35rem .65rem .35rem .4rem;
  text-align: left; color: #523a2b; background: #f8eee2;
  border: 1px solid #cdbca8; border-radius: .7rem; cursor: pointer;
}
.chat-model-reference:hover { background: #efe0cd; }
.chat-model-reference:focus-visible { outline: 2px solid #725039; outline-offset: 2px; }
.chat-model-reference img { width: 48px; height: 40px; object-fit: contain; flex: none; }
.chat-model-reference small { display: block; line-height: 1.35; font-size: .72rem; }
.chat-model-reference strong { display: block; line-height: 1.35; overflow-wrap: anywhere; }
.chat-model-reference__arrow { margin-inline-start: .25rem; }
</style>
