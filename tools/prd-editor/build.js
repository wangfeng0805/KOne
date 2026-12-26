// Build the two local ES modules. No Node runtime or CDN on the deployed server.
import {build} from 'esbuild'
import {readFileSync,writeFileSync,existsSync,readdirSync} from 'node:fs'
const packages = new Set()
for(const name of ['editor','diagram']){
  const result=await build({
    entryPoints:['./'+name+'.js'],format:'esm',bundle:true,metafile:true,
    minify:true,target:'es2021',outfile:'../../frontend/prd-'+name+'.js',
    external:['./prd-diagram.js'],legalComments:'inline',
    banner:{js:'/* Generated from tools/prd-editor. For licenses see prd-licenses.txt */'}
  })
  for(const path of Object.keys(result.metafile.inputs)){
    const pkg=path.match(/^node_modules\/(?:@[^/]+\/)?[^/]+/)?.[0]
    if(pkg) packages.add(pkg)
  }
}
const texts = new Map()
for(const dir of [...packages].sort()){
  const pkg=JSON.parse(readFileSync(dir+'/package.json'))
  const files=readdirSync(dir).filter(x=>/^licen[cs]e|^notice|^copying/i.test(x))
  const license = files.map(x=>readFileSync(dir+'/'+x,'utf8')).join('\n').trim()
  if(!license) console.warn('Check license',dir)
  texts.set(license,[...(texts.get(license)||[]),pkg.name+' '+pkg.version+' ('+pkg.license+')'])
}
writeFileSync('../../frontend/prd-licenses.txt',[...texts].map(([license,list])=>list.join('\n')+'\n\n'+license).join('\n\n'))

