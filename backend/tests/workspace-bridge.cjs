// Give each test its own loopback port, leaving a real desktop helper untouched.
module.exports = async function routeBridge(context, helper){
  await context.route('**/static/workspace-device.js*',async route=>{
    const response=await route.fetch();
    const body=(await response.text()).replace('http://127.0.0.1:17863',helper);
    await route.fulfill({response,body});
  });
};
