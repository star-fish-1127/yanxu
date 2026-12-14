<script setup lang="ts">
import * as echarts from 'echarts'
import { nextTick,onBeforeUnmount,ref,watch } from 'vue'
const props=defineProps<{heatmap:any}>(),el=ref<HTMLElement|null>(null)
let chart:echarts.ECharts|null=null
function render(){if(!el.value||!props.heatmap?.values?.length)return;chart=chart||echarts.init(el.value);const x=props.heatmap.x.map(Number),y=props.heatmap.y.map(Number);const data=props.heatmap.values.flatMap((row:any[],yi:number)=>row.map((value,xi)=>[xi,yi,value===null?null:Number(value)]));const numeric=data.map((d:any[])=>d[2]).filter((v:any)=>v!==null&&Number.isFinite(v));chart.setOption({tooltip:{formatter:(p:any)=>`驱动 ${x[p.value[0]].toFixed(3)}<br>参数 ${y[p.value[1]].toFixed(4)}<br>主锚 ${p.value[2]===null?'—':Number(p.value[2]).toFixed(2)} HKD`},grid:{left:70,right:25,top:25,bottom:60},xAxis:{type:'category',data:x.map((v:any)=>v.toFixed(3)),name:'盈利/现金驱动'},yAxis:{type:'category',data:y.map((v:any)=>v.toFixed(4)),name:'估值参数'},visualMap:{min:Math.min(...numeric),max:Math.max(...numeric),calculable:true,orient:'horizontal',left:'center',bottom:0,inRange:{color:['#f5d8d5','#fff1c7','#77c9b2']}},series:[{type:'heatmap',data,label:{show:true,formatter:(p:any)=>p.value[2]===null?'—':Number(p.value[2]).toFixed(1)},emphasis:{itemStyle:{shadowBlur:8}}}]},{notMerge:true});chart.resize()}
watch(()=>props.heatmap,()=>nextTick(render),{deep:true,immediate:true});onBeforeUnmount(()=>chart?.dispose())
</script>
<template><div ref="el" style="width:100%;height:390px" aria-label="敏感性热力图；下方表格提供等价数值"></div></template>
