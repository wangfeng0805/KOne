// Local ranking only. No document tokens or filenames are required by the product catalog.
;(() => {
  const generic=/产品|文档|管理|工作空间|系统|需求|设计|用例|测试|开发|修改|新增|功能|相关|资料|模块|更新|文件|通用|版本|业务|情况|分析|需要|说明|确认|流程|检查|支持|内容|技术|以及|是否/g;
  const skip=new Set('docx xlsx csv md js sql pdf txt java test api html json prd py ts'.split(' '));
  function terms(value) {
    const out=new Set();
    for (const part of value.toLowerCase().replace(generic,' ').match(/[a-z][a-z0-9_]+|[\u3400-\u9fff]{2,}/g)||[]) {
      if(skip.has(part))continue;
      if(/^[a-z]/.test(part))out.add(part);
      else for(let i=0;i<part.length-1;i++)out.add(part.slice(i,i+2));
    }
    return out;
  }
  // Rank with pairs, but only display phrases actually present in both texts.
  function explain(title,source,matched){
    const phrases=[];
    for(const word of title.toLowerCase().replace(generic,' ').match(/[a-z][a-z0-9_]+|[\u3400-\u9fff]{2,}/g)||[]){
      if(/^[a-z]/.test(word)){
        if(matched.includes(word))phrases.push(word);
        continue;
      }
      for(let i=0;i<word.length-1;){
        if(!matched.includes(word.slice(i,i+2))){i++;continue}
        let end=i+2;
        while(end<word.length&&end-i<20&&source.includes(word.slice(i,end+1)))end++;
        phrases.push(word.slice(i,end));i=end;
        if(phrases.length>=3)break;
      }
    }
    return [...new Set(phrases)].slice(0,3).join('、');
  }
  function related(rows,assets,version=''){
    if(!rows.length)return [];
    const source=rows.map(row=>[row.before,row.after,row.text,row.path].join(' ')).join(' ').toLowerCase();
    const labels=terms(source);
    const found=new Map();
    for (const a of assets) {
      if(version && a.version && a.version!==version)continue;
      const title=[a.title,a.module].join(' ');
      const keys=terms(title);
      const matched=[...keys].filter(k=>labels.has(k));
      if(!matched.length)continue;
      const key=a.kind+':'+a.id;
      found.set(key,{...a,reason:explain(title,source,matched),score:matched.length/Math.sqrt(keys.size)});
    }
    return [...found.values()].sort((a,b)=>b.score-a.score);
  }
  function localIntent(text,first,inTask=false) {
    if(/本地(?!编号)|本机|工作空间/.test(text))return true;
    return first && !inTask && !/禅道|#\d|https?:|^\d+$|(?:编写|生成|导入|上传|写|创建).*用例|需求全景|任务协作|我的\s*bug|发版风险|版本状态|研发进度/i.test(text);
  }
  function followup(text,last){
    return (last && /^(它|这些|上次|刚才|继续|那[么些]?|还有|这个)/.test(text) && last!==text ?
      last.slice(0,128)+' '+text : text).slice(0,500);
  }
  function citation(item){
    return (item.root+'/'+item.path).slice(-145).replace(/^[/\\]+/,'')+' · '+item.locator.slice(0,30)+' · '+item.version.slice(0,10);
  }
  function proposals(roles,rows){
    if(!rows.length)return [];
    const result=[];
    if(roles.includes('测试'))result.push('回归变化前后的用例，补测边界值和异常路径。');
    if(roles.some(r=>['研发负责人','后端','前端B','前端C','UI'].includes(r)))result.push('核对接口调用、字段校验和兼容性，检查相关任务与 Bug。');
    if(roles.includes('产品'))result.push('对照正式需求更新验收标准，确认草稿与现行规则的差异。');
    const diff=rows.map(x=>x.before+' '+x.after).join(' ');
    if(/限额|最多|至少|上限|小于|超过|次数|天内/.test(diff))result.push('限制条件有变化，分别验证低于、等于和超过阈值的结果。');
    if(/退款|退票/.test(diff))result.push('核对部分和全额退款后的可退余额、重复请求及原路退回结果。');
    if(/权限|角色|授权/.test(diff))result.push('分别用有权限、无权限和刚撤权的账号核对可见范围。');
    if(rows.some(x=>x.kind==='deleted'))result.push('本机来源已移除，核对引用是否需要替换。');
    return result.length?result:['从下方匹配的资料开始，核对变化是否影响当前版本。'];
  }
  const lib={related,localIntent,followup,citation,proposals};
  if(typeof module!=='undefined' && module.exports)module.exports=lib;
  else window.ProductLinks=lib;
})();
