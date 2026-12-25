<?php
/** Plugin Name: RaceFinder Import Identity */
if(!defined('ABSPATH'))exit;
require_once __DIR__.'/rf-import-transaction.php';

function rf_import_identity_record($id) {
    global $wpdb;
    return $wpdb->get_row($wpdb->prepare("SELECT p.ID,p.post_type,p.post_parent,p.post_status,p.guid,p.post_content_filtered AS identity_marker,i.trid,i.language_code AS lang FROM {$wpdb->posts} p LEFT JOIN {$wpdb->prefix}icl_translations i ON i.element_id=p.ID AND i.element_type=CONCAT('post_',p.post_type) WHERE p.ID=%d",(int)$id),ARRAY_A);
}
function rf_import_identity_tables() {
    global $wpdb;
    $names=[$wpdb->posts,$wpdb->postmeta,$wpdb->prefix.'icl_translations'];
    $placeholders=implode(',',array_fill(0,count($names),'%s'));
    $found=$wpdb->get_col($wpdb->prepare("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND ENGINE='InnoDB' AND TABLE_NAME IN ($placeholders)",...$names));
    if(count($found)!==count($names))throw new RuntimeException('Import identities require transactional WordPress tables');
}
add_action('rest_api_init',function(){
    register_rest_route('custom-api/v1','/import-identity/',[
        'methods'=>'POST','permission_callback'=>static function(){return current_user_can('manage_woocommerce');},
        'callback'=>'rf_import_identity',
    ]);
});
// Чистое чтение сохранённых ID, включая родителей вариантов: без привязки и создания.
add_action('rest_api_init',function(){
    register_rest_route('custom-api/v1','/import-saved-records/',[
        'methods'=>'GET','permission_callback'=>static function(){return current_user_can('manage_woocommerce');},
        'callback'=>'rf_import_saved_records',
    ]);
});
function rf_import_saved_records($request) {
    global $wpdb;
    $raw=(string)$request->get_param('ids');
    if(!preg_match('/^[1-9][0-9]*(,[1-9][0-9]*)*$/',$raw))return new WP_Error('rf_saved_ids','Invalid saved IDs',['status'=>400]);
    $ids=array_unique(array_map('intval',explode(',',$raw)));
    if(count($ids)>100)return new WP_Error('rf_saved_ids','Too many saved IDs',['status'=>400]);
    $records=[];
    foreach($ids as $id){
        $r=rf_import_identity_record($id);
        if(!$r||!in_array($r['post_type'],['product','product_variation'],true)||!current_user_can('edit_post',$id))return new WP_Error('rf_saved_missing','Saved WordPress record is unavailable',['status'=>409]);
        $records[$id]=$r;
        if($r['post_type']==='product_variation'){
            $parent=rf_import_identity_record($r['post_parent']);
            if(!$parent||$parent['post_type']!=='product'||!current_user_can('edit_post',(int)$parent['ID']))return new WP_Error('rf_saved_parent','Saved variation parent is unavailable',['status'=>409]);
            $records[(int)$parent['ID']]=$parent;
        }
    }
    // Восстановление отсутствующего ID второго языка опирается на ту же группу WPML.
    foreach(array_values($records) as $r){
        if($r['post_type']!=='product'||!$r['trid'])continue;
        $peers=$wpdb->get_col($wpdb->prepare("SELECT element_id FROM {$wpdb->prefix}icl_translations WHERE element_type='post_product' AND trid=%d",(int)$r['trid']));
        foreach($peers as $pid){
            $peer=rf_import_identity_record($pid);
            if(!$peer||!current_user_can('edit_post',(int)$pid))return new WP_Error('rf_saved_peer','Saved translation is unavailable',['status'=>409]);
            $records[(int)$pid]=$peer;
        }
    }
    $result=[];
    foreach($records as $r)$result[]=['id'=>(int)$r['ID'],'type'=>$r['post_type'],'parent_id'=>(int)$r['post_parent'],'language'=>$r['lang'],'translation_group'=>(int)$r['trid'],'status'=>$r['post_status']];
    return rest_ensure_response(['records'=>$result]);
}

function rf_import_identity($request) {
    global $wpdb;
    $key=(string)$request->get_param('key');$kind=(string)$request->get_param('kind');
    $lang=(string)$request->get_param('language');$parent=(int)$request->get_param('parent_id');
    $mode=(string)$request->get_param('mode');$expected=(int)$request->get_param('existing_id');
    if(!preg_match('/^[a-f0-9]{64}$/',$key)||!in_array($kind,['product','variation'],true)||!in_array($lang,['pt','en','es'],true)||!in_array($mode,['lookup','create'],true))return new WP_Error('rf_identity_input','Invalid import identity request',['status'=>400]);
    $type=$kind==='product'?'product':'product_variation';
    if($kind==='product')$parent=0;
    if($parent){$p=rf_import_identity_record($parent);if(!$p||$p['post_type']!=='product'||$p['lang']!==$lang||!current_user_can('edit_post',$parent))return new WP_Error('rf_identity_parent','Variation parent or language is invalid',['status'=>409]);}
    if($kind==='variation'&&!$parent)return new WP_Error('rf_identity_parent','A variation parent is required',['status'=>400]);
    $lock='rf_identity_'.substr($key,0,50);
    if((string)$wpdb->get_var($wpdb->prepare('SELECT GET_LOCK(%s,10)',$lock))!=='1')return new WP_Error('rf_identity_busy','This import identity is being processed',['status'=>409]);
    $transaction=null;$created_id=0;$id=0;$previous=apply_filters('wpml_current_language',null);
    // Служебный marker записывается в том же INSERT post; WooCommerce меняет GUID вариаций.
    $guid=home_url('/?rf_import_identity='.$key);
    $marker='rf_import_identity:'.$key;
    $mark=null;
    try{
        rf_import_identity_tables();$transaction=rf_import_transaction_begin();
        do_action('wpml_switch_language',$lang);
        $ids=$wpdb->get_col($wpdb->prepare("SELECT DISTINCT p.ID FROM {$wpdb->posts} p LEFT JOIN {$wpdb->postmeta} m ON m.post_id=p.ID AND m.meta_key='_rf_import_key_v1' WHERE p.post_type=%s AND p.post_parent=%d AND (p.guid=%s OR p.post_content_filtered=%s OR m.meta_value=%s)",$type,$parent,$guid,$marker,$key));
        $matches=[];$unassigned=[];
        foreach($ids as $candidate){
            $record=rf_import_identity_record($candidate);
            if($record['lang']===$lang)$matches[]=(int)$candidate;
            elseif(!$record['lang']&&!get_post_meta((int)$candidate,'_rf_import_identity_language_v1',true)&&($record['identity_marker']===$marker||$record['guid']===$guid))$unassigned[]=(int)$candidate;
        }
        if(!$matches&&count($unassigned)===1){
            $candidate=$unassigned[0];$record=rf_import_identity_record($candidate);
            if($record['post_status']==='draft'||$kind==='variation'&&$record['post_status']==='publish'){
                do_action('wpml_set_element_language_details',['element_id'=>$candidate,'element_type'=>'post_'.$type,'trid'=>false,'language_code'=>$lang,'source_language_code'=>null]);
                if(rf_import_identity_record($candidate)['lang']===$lang)$matches[]=$candidate;
            }
        }
        if(count($matches)>1)throw new RuntimeException('Multiple WordPress records have the same import identity');
        if($ids&&!$matches&&!$expected)throw new RuntimeException('The import identity exists in another language or has incomplete ownership');
        $id=$matches[0]??0;
        if($expected&&$id&&$expected!==$id)throw new RuntimeException('Saved ID conflicts with the recovered import identity');
        if($expected&&!$id)$id=$expected;
        if($id){
            $record=rf_import_identity_record($id);
            if(!$record||$record['post_type']!==$type||(int)$record['post_parent']!==$parent||$record['lang']!==$lang||in_array($record['post_status'],['trash','auto-draft'],true)||!current_user_can('edit_post',$id))throw new RuntimeException('Saved import ID has an invalid owner, parent, language or status');
            $origin=(int)$request->get_param('origin_id');
            if($kind==='product'&&$origin){
                $origin_record=rf_import_identity_record($origin);
                if(!$origin_record||$origin_record['post_type']!=='product'||!$record['trid']||(int)$origin_record['trid']!==(int)$record['trid'])throw new RuntimeException('Saved product belongs to another translation group');
            }
            $old=(string)get_post_meta($id,'_rf_import_key_v1',true);
            // Скопированная WPML meta другого языка не является авторитетной привязкой.
            $bound_lang=(string)get_post_meta($id,'_rf_import_identity_language_v1',true);
            if($old&&$old!==$key&&($bound_lang===$lang||$record['guid']===home_url('/?rf_import_identity='.$old)))throw new RuntimeException('Saved ID belongs to another import identity');
        }elseif($mode==='create'){
            $payload=$request->get_param('payload');if(!is_array($payload))throw new RuntimeException('Product payload is missing');
            $payload['lang']=$lang;
            if($kind==='product'){$payload['status']='draft';$payload['type']='variable';}
            $marked=false;
            $mark=static function($data,$postarr,$unsanitized,$update)use(&$marked,$type,$parent,$marker){
                if(!$update&&!$marked&&($data['post_type']??'')===$type&&(int)($data['post_parent']??0)===$parent){$data['post_content_filtered']=$marker;$marked=true;}
                return $data;
            };
            add_filter('wp_insert_post_data',$mark,PHP_INT_MAX,4);
            $path=$kind==='product'?'/wc/v3/products':'/wc/v3/products/'.$parent.'/variations';
            $inner=new WP_REST_Request('POST',$path);$inner->set_body_params($payload);$inner->set_query_params(['lang'=>$lang]);
            $response=rest_do_request($inner);
            remove_filter('wp_insert_post_data',$mark,PHP_INT_MAX);$mark=null;
            if($response->is_error())throw new RuntimeException('WooCommerce rejected idempotent creation: '.wp_json_encode($response->get_data()));
            $body=$response->get_data();$id=(int)($body['id']??0);$created_id=$id;
            $record=$id?rf_import_identity_record($id):null;
            if(!$record||$record['identity_marker']!==$marker)throw new RuntimeException('WordPress did not persist the atomic import identity');
            if($record['lang']!==$lang){
                do_action('wpml_set_element_language_details',['element_id'=>$id,'element_type'=>'post_'.$type,'trid'=>false,'language_code'=>$lang,'source_language_code'=>null]);
                $record=rf_import_identity_record($id);
            }
            if($record['lang']!==$lang||(int)$record['post_parent']!==$parent)throw new RuntimeException('Created import record has the wrong language or parent');
        }
        if($id){
            update_post_meta($id,'_rf_import_key_v1',$key);
            update_post_meta($id,'_rf_import_identity_language_v1',$lang);
            $uuid=$request->get_param('row_uuid');
            if($kind==='variation'&&is_string($uuid)&&preg_match('/^[a-f0-9]{32}$/',$uuid)){
                $old_uuid=(string)get_post_meta($id,'_rf_import_row_uuid_v1',true);
                if($old_uuid&&$old_uuid!==$uuid)throw new RuntimeException('Saved variation row identity cannot be replaced');
                update_post_meta($id,'_rf_import_row_uuid_v1',$uuid);
            }
            if((string)$wpdb->get_var($wpdb->prepare("SELECT meta_value FROM {$wpdb->postmeta} WHERE post_id=%d AND meta_key='_rf_import_key_v1' ORDER BY meta_id DESC LIMIT 1",$id))!==$key)throw new RuntimeException('The import key was not saved');
        }
        rf_import_transaction_end($transaction,true);$transaction=null;
        return rest_ensure_response(['id'=>$id?:null,'created'=>(bool)$created_id,'language'=>$lang,'parent_id'=>$parent,'row_uuid'=>$id?(string)get_post_meta($id,'_rf_import_row_uuid_v1',true):null]);
    }catch(Throwable $error){
        if($transaction)rf_import_transaction_end($transaction,false);
        if($id){clean_post_cache($id);wp_cache_delete($id,'post_meta');}
        return new WP_Error('rf_identity_failed',$error->getMessage(),['status'=>409]);
    }finally{
        if($mark)remove_filter('wp_insert_post_data',$mark,PHP_INT_MAX);
        do_action('wpml_switch_language',$previous);
        $wpdb->get_var($wpdb->prepare('SELECT RELEASE_LOCK(%s)',$lock));
    }
}
